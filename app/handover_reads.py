"""Request-local inputs for already authorized reservation/contract read surfaces.

This context is deliberately supplied only by read models. Writers keep using
their ordinary queries, locks and final state checks.
"""
from collections.abc import Mapping

from sqlalchemy import func, select

from app.errors import Problem


def _records(values):
    values = values.values() if isinstance(values, Mapping) else values
    return [dict(value) for value in values]


class HandoverReads:
    def __init__(self, request, session, reservations, contracts=(), *, actor=None, root=None):
        self.request, self.session = request, session
        self.db = request.app.state.db
        self.admin_id = actor.admin["admin_id"] if actor is not None else None
        self.reservations = {row["reservation_id"]: row for row in _records(reservations)}
        self.contracts = {row["rental_contract_id"]: row for row in _records(contracts)}
        self.model_cache, self.status_cache = {}, {}
        self._assignment_inputs, self._spots = {}, {}
        self._contract_reservations = self._users = self._payments = None
        if root is not None:
            self._spots[root["spot_master_id"]] = dict(root)
        self.active = dict.fromkeys(self.reservations)
        from app.handover_privacy import ENDED, terminal_times
        self.ended_at = terminal_times(self.db, session, [ident for ident, row in self.reservations.items()
            if row['reservation_status'] in ENDED])
        self.display = dict.fromkeys(self.reservations)
        contract_ids = {row["handover_id"] for row in self.contracts.values() if row.get("handover_id")}
        self.by_id = {}
        self._load_handovers(contract_ids)

    def _load_handovers(self, contract_ids, *, reservation_ids=None):
        from app.handover import is_v2
        candidates = self.reservations if reservation_ids is None else reservation_ids
        ids = {ident for ident in candidates if is_v2(self.reservations[ident])}
        if not ids and not contract_ids:
            return
        h = self.db.table("MSP_RENTAL_HANDOVER")
        if ids:
            for value in self.session.execute(select(h).where(
                    h.c.reservation_id.in_(ids), h.c.handover_status != "CANCELED")).mappings():
                row = dict(value)
                self.active[row["reservation_id"]] = row
                self.by_id[row["handover_id"]] = row

        pointers = {ident: (self.reservations[ident].get("required_criteria_json") or {}).get("handoverId")
                    for ident in ids if self.active[ident] is None}
        explicit = {value for value in pointers.values() if value} | contract_ids
        missing_ids = explicit.difference(self.by_id)
        self.by_id.update({ident: None for ident in missing_ids})
        if missing_ids:
            for value in self.session.execute(select(h).where(h.c.handover_id.in_(missing_ids))).mappings():
                self.by_id[value["handover_id"]] = dict(value)

        latest = {}
        fallback = {ident for ident, pointer in pointers.items() if not pointer}
        if fallback:
            ranked = select(h, func.row_number().over(partition_by=h.c.reservation_id,
                order_by=[h.c.created_at.desc(), h.c.handover_id.desc()]).label("read_rank")).where(
                    h.c.reservation_id.in_(fallback)).subquery()
            for value in self.session.execute(select(ranked).where(ranked.c.read_rank == 1)).mappings():
                row = {key: value[key] for key in h.c.keys()}
                latest[row["reservation_id"]] = row
                self.by_id[row["handover_id"]] = row
        for ident in ids:
            row = self.active[ident]
            if row is None:
                pointer = pointers.get(ident)
                if pointer:
                    candidate = self.by_id.get(pointer)
                    # A reservation pointer must belong to that reservation.
                    row = candidate if candidate and candidate["reservation_id"] == ident else None
                else:
                    row = latest.get(ident)
            self.display[ident] = row

    def current(self, reservation_id, *, include_canceled=True):
        return (self.display if include_canceled else self.active).get(reservation_id)

    def for_contract(self, contract):
        return self.by_id.get(contract.get("handover_id"))

    def reservation(self, reservation_id):
        if reservation_id not in self.reservations:
            # Only used for a directly referenced contract handover whose parent
            # was not part of a list's reservation projection.
            t = self.db.table("MSP_RESERVATION")
            row = self.session.execute(select(t).where(t.c.reservation_id == reservation_id)).mappings().first()
            if row is None:
                raise Problem(404, "RESERVATION_NOT_FOUND")
            self.reservations[reservation_id] = dict(row)
            self.active[reservation_id] = self.display[reservation_id] = None
            self._load_handovers(set(), reservation_ids={reservation_id})
            self._contract_reservations = self._users = self._payments = None
        return self.reservations[reservation_id]

    def spot(self, spot_id):
        if spot_id not in self._spots:
            t = self.db.table("MSP_SPOT_MASTER")
            self._spots[spot_id] = dict(self.session.execute(select(t).where(t.c.spot_master_id == spot_id)).mappings().one())
        return self._spots[spot_id]

    def require_no_contract(self, reservation):
        if self._contract_reservations is None:
            t = self.db.table("MSP_RENTAL_CONTRACT")
            self._contract_reservations = set(self.session.scalars(select(t.c.reservation_id).where(
                t.c.reservation_id.in_(self.reservations))))
        if reservation["reservation_id"] in self._contract_reservations:
            raise Problem(409, "RESERVATION_ALREADY_HANDED_OVER")

    def customer(self, ident):
        if self._users is None:
            t = self.db.table("MSP_RENTAL_USER")
            ids = {row["uid_token"] for row in self.reservations.values()}
            self._users = {row["uid_token"]: dict(row) for row in self.session.execute(
                select(t).where(t.c.uid_token.in_(ids))).mappings()}
        row = self._users.get(ident)
        if row is None:
            raise Problem(404, "RENTAL_CUSTOMER_NOT_FOUND")
        return row

    def payments(self, reservation_id):
        if self._payments is None:
            t = self.db.table("MSP_RENTAL_PAYMENT")
            self._payments = {ident: [] for ident in self.reservations}
            for row in self.session.execute(select(t).where(t.c.reservation_id.in_(self.reservations))).mappings():
                self._payments[row["reservation_id"]].append(dict(row))
        return self._payments.get(reservation_id, [])

    def require_no_payment_records(self, reservation):
        # EXTERNAL guards intentionally consider every payment environment.
        if self.payments(reservation["reservation_id"]):
            raise Problem(409, "PAYMENT_STATE_INCONSISTENT")

    def assignment_inputs(self, spot, model_id, tiers):
        key = spot["spot_master_id"], model_id
        if key not in self._assignment_inputs:
            t = self.db.table("MSP_RESERVATION")
            reservations = [dict(row) for row in self.session.execute(select(t).where(
                t.c.spot_master_id == key[0], t.c.model_id == model_id,
                t.c.reservation_status == "APPROVED")).mappings()]
            ids = [row["reservation_id"] for row in reservations
                   if (row.get("required_criteria_json") or {}).get("handoverFlowVersion") == 2]
            started = set()
            if ids:
                h = self.db.table("MSP_RENTAL_HANDOVER")
                started = set(self.session.scalars(select(h.c.reservation_id).where(
                    h.c.reservation_id.in_(ids), h.c.customer_started_at.is_not(None),
                    h.c.handover_status != "CANCELED")))
            self._assignment_inputs[key] = {"tiers": tiers, "reservations": reservations,
                                            "started_handovers": started}
        return self._assignment_inputs[key]
