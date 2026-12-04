"""Request-local handover inputs preserve legacy eligibility on isolated data."""
from types import SimpleNamespace

from sqlalchemy import event, select
from sqlalchemy.orm import Session

from app.handover import eligibility
from app.handover_reads import HandoverReads
from app.security import principal
from test_booking_list_optimization import booking_list_data
from test_external_reservations import external
from test_images import image_urls
from test_pending_reservation_approval import pending_bookings


def test_late_parent_loads_its_active_handover_without_reloading_the_page(booking_list_data):
    ctx = booking_list_data
    request = SimpleNamespace(app=ctx["app"], headers=ctx["admin"])
    db = ctx["db"]
    r, h, m = (db.table(name) for name in
               ("MSP_RESERVATION", "MSP_RENTAL_HANDOVER", "MSP_SPOT_MASTER"))
    with Session(ctx["engine"]) as session:
        actor = principal(request, session)
        root = session.execute(select(m).where(m.c.spot_master_id == "root")).mappings().one()
        initial = session.execute(select(r).where(r.c.reservation_id == "list-active")).mappings().one()
        ready = session.execute(select(h).where(h.c.handover_id == "h-ready")).mappings().one()
        expected = eligibility(request, session, ready, admin_id=actor.admin["admin_id"])
        assert expected["canStartRental"] is True
        reads = HandoverReads(request, session, [initial],
            [{"rental_contract_id": "read-only-reference", "handover_id": "h-ready"}], actor=actor, root=root)
        statements = []

        def collect(conn, cursor, statement, parameters, context, many):
            statements.append((statement, parameters))

        event.listen(ctx["engine"], "before_cursor_execute", collect)
        try:
            assert reads.reservation("list-ready")["reservation_id"] == "list-ready"
            assert reads.current("list-ready", include_canceled=False)["handover_id"] == "h-ready"
            assert reads.current("list-active")["handover_id"] == "h-active"
            assert reads.reservation("list-ready")["reservation_id"] == "list-ready"
        finally:
            event.remove(ctx["engine"], "before_cursor_execute", collect)
        assert len(statements) == 2  # New parent and its active handover, once each.
        handover_queries = [(sql, parameters) for sql, parameters in statements if "MSP_RENTAL_HANDOVER" in sql]
        assert len(handover_queries) == 1
        parameters = handover_queries[0][1]
        values = parameters.values() if isinstance(parameters, dict) else parameters
        assert set(values) == {"list-ready", "CANCELED"}
        assert eligibility(request, session, ready, admin_id=actor.admin["admin_id"], read_context=reads) == expected
