"""Exact same-model interval assignment; caller holds the spot and vehicle locks."""
from collections import defaultdict
from datetime import datetime, timedelta

from ortools.sat.python import cp_model
from sqlalchemy import select, update

from app.errors import Problem
from app.pricing import daily_price, load_tiers
from app.rental_common import MOVABLE, day_end, is_open, local_date, rows
from app.security import now


def reservation_end(request, reservation):
    return day_end(request, local_date(request, reservation["end_datetime"]))


def price_key(item, tiers):
    return item["rental"]["price_type"], daily_price(item, tiers)


def reservation_price(reservation, vehicles, tiers):
    criteria = reservation.get("required_criteria_json") or {}
    if not isinstance(criteria, dict):
        raise Problem(409, "RESERVATION_CRITERIA_INVALID")
    if "priceType" in criteria or "dailyPrice" in criteria:
        kind, price = criteria.get("priceType"), criteria.get("dailyPrice")
        if kind not in ("BASIC", "PREMIUM") or type(price) is not int or price < 0:
            raise Problem(409, "RESERVATION_PRICE_INVALID")
        return kind, price
    assigned = vehicles.get(reservation["assigned_vehicle_id"])
    if assigned is None:
        raise Problem(409, "RESERVATION_PRICE_UNAVAILABLE")
    result = price_key(assigned, tiers)
    if result[1] is None:
        raise Problem(409, "PRICE_NOT_CONFIGURED")
    return result


def solve_intervals(jobs, fixed, *, timeout=2.0):
    """jobs: (key, start_us, end_us, candidate_ids, preferred_id)."""
    model = cp_model.CpModel()
    intervals = defaultdict(list)
    choices, changes = {}, []
    for vehicle, start, end in fixed:
        if end > start:
            intervals[vehicle].append(model.new_fixed_size_interval_var(start, end - start, "fixed"))
    for key, start, end, candidates, preferred in jobs:
        if end <= start or not candidates:
            raise Problem(409, "VEHICLE_UNAVAILABLE")
        variables = {}
        for vehicle in sorted(candidates):
            present = model.new_bool_var(f"{key}:{vehicle}")
            intervals[vehicle].append(model.new_optional_fixed_size_interval_var(start, end - start, present, "booking"))
            variables[vehicle] = present
            if vehicle != preferred:
                changes.append(present)
        model.add_exactly_one(variables.values())
        choices[key] = variables
    for group in intervals.values():
        model.add_no_overlap(group)
    model.minimize(sum(changes))
    solver = cp_model.CpSolver()
    solver.parameters.max_time_in_seconds = timeout
    solver.parameters.num_search_workers = 1
    solver.parameters.random_seed = 0
    result = solver.solve(model)
    if result == cp_model.INFEASIBLE:
        raise Problem(409, "VEHICLE_UNAVAILABLE")
    if result not in (cp_model.OPTIMAL, cp_model.FEASIBLE):
        raise Problem(503, "AVAILABILITY_CHECK_TIMEOUT")
    return {key: next(v for v, flag in candidates.items() if solver.value(flag)) for key, candidates in choices.items()}


def compute_assignment(request, session, spot, vehicles, contracts, *, candidate=None, checkout=None,
                       maintenance=None, omit_reservation=None, search_inputs=None):
    at = now()
    tiers = load_tiers(request, session, spot["spot_master_id"]) if search_inputs is None else search_inputs["tiers"]
    models = {x["rental"]["model_id"] for x in vehicles.values()}
    if len(models) != 1:
        raise Problem(409, "MODEL_ASSIGNMENT_INCONSISTENT")
    t = request.app.state.db.table("MSP_RESERVATION")
    # Request-time vehicle links are informational; capacity is held on approval.
    reservations = (rows(session, t, t.c.spot_master_id == spot["spot_master_id"],
                         t.c.model_id.in_(models), t.c.reservation_status == "APPROVED")
                    if search_inputs is None else search_inputs["reservations"])
    reservations = [r for r in reservations if r["reservation_status"] == "APPROVED"
                    and r["reservation_id"] != omit_reservation and reservation_end(request, r) > at]
    started_handovers = set()
    v2_ids = [r["reservation_id"] for r in reservations
              if (r.get("required_criteria_json") or {}).get("handoverFlowVersion") == 2]
    if search_inputs is not None:
        started_handovers = search_inputs["started_handovers"]
    elif v2_ids:
        h = request.app.state.db.table("MSP_RENTAL_HANDOVER")
        started_handovers = set(session.scalars(select(h.c.reservation_id).where(
            h.c.reservation_id.in_(v2_ids), h.c.customer_started_at.is_not(None), h.c.handover_status != "CANCELED")))
    if candidate:
        reservations.append(candidate)
    start = min([at] + [r["start_datetime"] for r in reservations])
    end = max([at + timedelta(days=1)] + [reservation_end(request, r) for r in reservations] +
              ([checkout[2]] if checkout else []) + ([maintenance[2]] if maintenance else []))
    origin = datetime(2000, 1, 1)

    def tick(value):
        delta = value - origin
        return (delta.days * 86400 + delta.seconds) * 1000000 + delta.microseconds

    fixed, jobs = [], []
    for ident, item in vehicles.items():
        state, model = item["state"], item["model"]
        active = [c for c in contracts if c["vehicle_id"] == ident and is_open(c)]
        inconsistent = (state is None or model is None or len(active) > 1 or
                        state["status"] == "ON_RENT" and not active or
                        active and state["status"] != "ON_RENT")
        if inconsistent:
            raise Problem(409, "RENTAL_STATE_INCONSISTENT")
        if item.get("recoveryReservationIds") or not item["vehicle"]["is_active"] or not item["rental"]["rental_enabled"] or not model["is_active"] or state["status"] == "DISABLED":
            fixed.append((ident, tick(start), tick(end)))
            continue
        if state["status"] in ("MAINTENANCE", "UNTRACKED_RENT") and (not maintenance or maintenance[0] != ident):
            period_column = "untracked_rent_until" if state["status"] == "UNTRACKED_RENT" else "maintenance_until"
            if state.get(period_column) is None:
                raise Problem(409, "RENTAL_STATE_INCONSISTENT")
            until = day_end(request, state[period_column])
            if state["status"] == "UNTRACKED_RENT":
                until = max(until, day_end(request, local_date(request, at)))
            if until > at:
                fixed.append((ident, tick(max(start, state["status_changed_at"])), tick(until)))
        for contract in [c for c in contracts if c["vehicle_id"] == ident and c["contract_status"] != "CANCELED"]:
            cs = contract["actual_start_time"]
            ce = contract["actual_end_time"]
            if cs is None or contract["contract_status"] == "RETURNED" and ce is None:
                raise Problem(409, "RENTAL_STATE_INCONSISTENT")
            if ce is None:
                planned = contract["planned_end_date"]
                ce = day_end(request, planned) if planned else end
                if contract["contract_status"] == "OVERDUE" or ce <= at:
                    ce = end
            if cs < end and ce > start:
                fixed.append((ident, tick(max(cs, start)), tick(min(ce, end))))
    for ident, begin, finish in [x for x in (checkout, maintenance) if x]:
        fixed.append((ident, tick(begin), tick(finish)))
    linked = {c["reservation_id"] for c in contracts if c["reservation_id"]}
    for r in reservations:
        if r["reservation_id"] in linked:
            raise Problem(409, "RENTAL_STATE_INCONSISTENT")
        expected = reservation_price(r, vehicles, tiers)
        onsite_vehicle = (r.get("required_criteria_json") or {}).get("onsiteVehicleId")
        # A shop price edit must not invalidate an already assigned quote.
        eligible = [ident for ident, item in vehicles.items() if price_key(item, tiers) == expected
                    or ident == r.get("assigned_vehicle_id") or ident == onsite_vehicle]
        if onsite_vehicle:
            eligible = [ident for ident in eligible if ident == onsite_vehicle]
        if r.get("reservation_status") == "APPROVED" or (r.get("required_criteria_json") or {}).get("requestedVehicleId"):
            eligible = [ident for ident in eligible if ident == r["assigned_vehicle_id"]]
        if r["vehicle_assignment_status"] == "LOCKED" or r["reservation_id"] in started_handovers:
            eligible = [ident for ident in eligible if ident == r["assigned_vehicle_id"]]
        elif r["vehicle_assignment_status"] not in MOVABLE + ("SOFT_HOLD",):
            raise Problem(409, "RESERVATION_ASSIGNMENT_INVALID")
        jobs.append((r["reservation_id"], tick(r["start_datetime"]), tick(reservation_end(request, r)), eligible, r["assigned_vehicle_id"]))
    timeout = request.app.state.settings.availability_timeout_seconds
    if search_inputs is not None:
        timeout = min(timeout, search_inputs.get("timeout", timeout))
    assignments = solve_intervals(jobs, fixed, timeout=timeout)
    return assignments, {r["reservation_id"]: r for r in reservations}


def reservation_history(request, session, previous, values, event, actor_id, reason=None, *, customer=False):
    from app.notifications import record_notification
    new = {**previous, **values}
    if new["reservation_status"] in ("CANCELED", "REJECTED", "EXPIRED", "NO_RESPONSE"):
        from app.handover import close_for_reservation
        close_for_reservation(request, session, new, reason or event)
    from app.chat import queue_booking_chat
    queue_booking_chat(request, session, new["reservation_id"], new["reservation_status"])
    h = request.app.state.db.table("MSP_RESERVATION_HISTORY")
    session.execute(h.insert().values(reservation_id=previous["reservation_id"], event_type=event,
        previous_reservation_status=previous["reservation_status"], new_reservation_status=new["reservation_status"],
        previous_vehicle_id=previous["assigned_vehicle_id"], new_vehicle_id=new["assigned_vehicle_id"],
        previous_assignment_status=previous["vehicle_assignment_status"], new_assignment_status=new["vehicle_assignment_status"],
        # The shared database keeps changed_by as an FK to MSP_ADMIN.
        # Customer identities belong in the existing JSON audit field instead.
        reason=reason, changed_by=None if customer else actor_id, created_at=now(),
        **({"details": {"actorType": "CUSTOMER", "actorId": actor_id}} if customer else {})))
    if event in ("REQUESTED", "APPROVED", "REJECTED", "CANCELLED", "EXPIRED", "HANDOVER_PENDING", "HANDED_OVER"):
        record_notification(request.app.state.db, session, new["spot_master_id"], "RESERVATION_" + event,
            "RESERVATION", new["reservation_id"], "reservation:" + new["reservation_id"] + ":" + event)


def apply_assignments(request, session, assignments, reservations, actor_id, *, skip=None):
    table = request.app.state.db.table("MSP_RESERVATION")
    for ident, vehicle_id in assignments.items():
        previous = reservations[ident]
        # Pending requests do not participate in other reservations' assignments.
        if previous["reservation_status"] == "REQUESTED":
            continue
        if ident == skip or previous["assigned_vehicle_id"] == vehicle_id:
            continue
        values = dict(assigned_vehicle_id=vehicle_id, vehicle_assignment_status="REALLOCATED", vehicle_assigned_at=now(), updated_at=now())
        result = session.execute(update(table).where(table.c.reservation_id == ident,
            table.c.reservation_status == "APPROVED", table.c.vehicle_assignment_status.in_(MOVABLE)).values(**values))
        if result.rowcount != 1:
            raise Problem(409, "RESERVATION_CHANGED")
        reservation_history(request, session, previous, values, "VEHICLE_REASSIGNED", actor_id)
        if (previous.get("required_criteria_json") or {}).get("handoverFlowVersion") == 2:
            from app.handover import current, save
            h = current(request, session, ident, include_canceled=False)
            if h and h["handover_status"] == "NOT_STARTED":
                save(request, session, h, vehicle_id=vehicle_id)
