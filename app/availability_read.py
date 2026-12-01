"""Request-local inputs for the public availability search; never used for writes."""
import logging
from collections import Counter, defaultdict
from contextlib import contextmanager
from time import perf_counter

from sqlalchemy import event, or_, select
from sqlalchemy.exc import DBAPIError

from app.errors import Problem
from app.rental_common import rows

logger = logging.getLogger("uvicorn.error")


def remaining_seconds(metrics):
    remaining = metrics["deadline"] - perf_counter()
    if remaining <= 0:
        raise Problem(503, "AVAILABILITY_CHECK_TIMEOUT")
    return remaining


def load_search(request, session, spots, body):
    db = request.app.state.db
    spot_ids = [s["spot_master_id"] for s in spots]
    groups, delivery = {}, defaultdict(list)
    if not spot_ids:
        return [], groups, delivery
    model, vehicle, rental, history = (db.table(n) for n in (
        "MSP_VEHICLE_MODEL", "MSP_VEHICLE", "MSP_RENTAL_VEHICLE", "MSP_VEHICLE_SPOT_HISTORY"))
    owned = select(rental.c.vehicle_id).join(vehicle, vehicle.c.vehicle_id == rental.c.vehicle_id).join(
        history, history.c.vehicle_id == rental.c.vehicle_id).where(
        rental.c.model_id == model.c.model_id, history.c.spot_master_id.in_(spot_ids), history.c.released_at.is_(None)).exists()
    models = rows(session, model, model.c.is_active == 1, model.c.cc >= body.minCc,
                  model.c.cc <= body.maxCc if body.maxCc is not None else True, owned)
    if not models:
        return [], groups, delivery
    model_rows = {m["model_id"]: m for m in models}
    rental_columns = ("model_id", "price_type", "premium_daily_price", "rental_enabled")
    records = list(session.execute(select(vehicle, history.c.spot_master_id.label("search_spot_id"),
        *(rental.c[name].label("rental_" + name) for name in rental_columns)).join(
        rental, rental.c.vehicle_id == vehicle.c.vehicle_id).join(history, history.c.vehicle_id == vehicle.c.vehicle_id).where(
        history.c.spot_master_id.in_(spot_ids), history.c.released_at.is_(None),
        rental.c.model_id.in_(model_rows)).order_by(vehicle.c.vehicle_id)).mappings())
    ids = {r["vehicle_id"] for r in records}
    ownership = Counter(r["vehicle_id"] for r in rows(session, history,
        history.c.vehicle_id.in_(ids), history.c.released_at.is_(None)))
    state = db.table("MSP_VEHICLE_STATUS")
    states = {r["vehicle_id"]: r for r in rows(session, state, state.c.vehicle_id.in_(ids))}
    contracts = defaultdict(list)
    contract = db.table("MSP_RENTAL_CONTRACT")
    for row in rows(session, contract, contract.c.vehicle_id.in_(ids)):
        contracts[row["vehicle_id"]].append(row)
    tier = db.table("MSP_RENTAL_TIER")
    all_tiers = rows(session, tier, or_(
        tier.c.spot_master_id.is_(None) & (tier.c.tier_type == "BASE"),
        tier.c.spot_master_id.in_(spot_ids) & (tier.c.tier_type == "BASIC")))
    tiers = {ident: [t for t in all_tiers if t["spot_master_id"] is None or t["spot_master_id"] == ident]
             for ident in spot_ids}
    for row in records:
        ident, spot_id, model_id = row["vehicle_id"], row["search_spot_id"], row["rental_model_id"]
        key = spot_id, model_id
        group = groups.setdefault(key, {"vehicles": {}, "contracts": [], "inconsistent": False,
            "assignment": {"tiers": tiers[spot_id], "reservations": [], "started_handovers": set()}})
        group["inconsistent"] |= ident in group["vehicles"] or ownership[ident] != 1
        group["vehicles"][ident] = {"vehicle": {c.name: row[c.name] for c in vehicle.c},
            "rental": {name: row["rental_" + name] for name in rental_columns},
            "model": model_rows[model_id], "state": states.get(ident)}
        group["contracts"].extend(contracts[ident])
    booking = db.table("MSP_RESERVATION")
    recovery_statuses = ("APPROVED", "HANDOVER_PENDING", "EXPIRED")
    reservations = rows(session, booking, or_(
        booking.c.spot_master_id.in_(spot_ids) & booking.c.model_id.in_(model_rows) &
        booking.c.reservation_status.in_(("REQUESTED", "APPROVED")),
        booking.c.assigned_vehicle_id.in_(ids) & booking.c.reservation_status.in_(recovery_statuses)))
    recovery, v2_ids = defaultdict(list), []
    for row in reservations:
        key = row["spot_master_id"], row["model_id"]
        if key in groups and row["reservation_status"] in ("REQUESTED", "APPROVED"):
            groups[key]["assignment"]["reservations"].append(row)
            criteria = row.get("required_criteria_json") or {}
            if isinstance(criteria, dict) and criteria.get("handoverFlowVersion") == 2:
                v2_ids.append(row["reservation_id"])
        if row["reservation_status"] in recovery_statuses:
            recovery[row["assigned_vehicle_id"]].append(row)
    started = set()
    if v2_ids:
        handover = db.table("MSP_RENTAL_HANDOVER")
        started = set(session.scalars(select(handover.c.reservation_id).where(
            handover.c.reservation_id.in_(v2_ids), handover.c.customer_started_at.is_not(None),
            handover.c.handover_status != "CANCELED")))
    for group in groups.values():
        group["assignment"]["started_handovers"] = started
        group["recovery"] = [r for ident in group["vehicles"] for r in recovery[ident]]
    if body.deliveryRequested:
        link, region = db.table("MSP_SPOT_DELIVERY_REGION"), db.table("MSP_DELIVERY_REGION")
        for row in session.execute(select(link, region).join(region, region.c.delivery_region_id == link.c.delivery_region_id).where(
                link.c.spot_master_id.in_(spot_ids), link.c.is_delivery_enabled == 1, region.c.is_active == 1)).mappings():
            delivery[row["spot_master_id"]].append(row)
    return models, groups, delivery


@contextmanager
def search_metrics(session, settings):
    """Count only this request's connection; never log SQL or request values."""
    metrics = {"sql_count": 0, "sql_ms": 0.0, "assignment_count": 0, "assignment_ms": 0.0, "items": 0}
    started = perf_counter()
    metrics["deadline"] = started + settings.availability_request_timeout_seconds
    connection = session.connection()
    pending = None

    def before(conn, cursor, statement, parameters, context, executemany):
        nonlocal pending
        remaining = remaining_seconds(metrics)
        if conn.dialect.name == "mysql" and statement.lstrip().upper().startswith("SELECT "):
            milliseconds = max(1, min(settings.availability_query_timeout_ms, int(remaining * 1000)))
            statement = "SELECT /*+ MAX_EXECUTION_TIME(" + str(milliseconds) + ") */" + statement.lstrip()[6:]
        pending = perf_counter()
        metrics["sql_count"] += 1
        return statement, parameters

    def after(conn, cursor, statement, parameters, context, executemany):
        nonlocal pending
        metrics["sql_ms"] += (perf_counter() - pending) * 1000
        pending = None

    event.listen(connection, "before_cursor_execute", before, retval=True)
    event.listen(connection, "after_cursor_execute", after)
    outcome = "success"
    try:
        yield metrics
        remaining_seconds(metrics)
    except DBAPIError as error:
        outcome = "error"
        if getattr(error.orig, "args", ()) and error.orig.args[0] in (3024, 1317):
            raise Problem(503, "AVAILABILITY_CHECK_TIMEOUT") from None
        raise
    except Exception:
        outcome = "error"
        raise
    finally:
        if pending is not None:
            metrics["sql_ms"] += (perf_counter() - pending) * 1000
        event.remove(connection, "before_cursor_execute", before)
        event.remove(connection, "after_cursor_execute", after)
        logger.info("availability_search outcome=%s total_ms=%.2f sql_count=%d sql_ms=%.2f "
                    "assignment_count=%d assignment_ms=%.2f items=%d", outcome,
                    (perf_counter() - started) * 1000, metrics["sql_count"], metrics["sql_ms"],
                    metrics["assignment_count"], metrics["assignment_ms"], metrics["items"])
