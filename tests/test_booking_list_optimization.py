"""Read-only list batching regressions on disposable, synthetic SQLite data.

The golden hashes cover complete HTTP JSON from the pre-optimization ee1985c
source plus approved 2026-12-04 privacy metadata and private-field redactions.
The OpenAPI addition of the separate 2026-12-08 statistics routes is recorded
independently; existing operation/schema and business response hashes are preserved.
The OpenAPI hash includes the corresponding contract changes. Only expiring S3 signing query parameters are normalized. No customer
data, real credentials, network services or service database are used.
"""
import copy
import hashlib
import json
import os
from datetime import date, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from urllib.parse import urlsplit, urlunsplit

import pytest
from sqlalchemy import event, func, select

from app.rental_common import midnight
from app.security import sign_user_access
from test_external_reservations import external
from test_images import image_urls
from test_pending_reservation_approval import pending_bookings

BASE = "/api/v1/nadree/rental"
AT = datetime(2035, 5, 7, 4)
DAY = AT.date()
GOLDEN = Path(__file__).parent / "fixtures" / "booking-list-before-optimization.json"


def normalized(value):
    if isinstance(value, dict):
        return {k: normalized(v) for k, v in value.items()}
    if isinstance(value, list):
        return [normalized(v) for v in value]
    if isinstance(value, str) and value.startswith("https://"):
        parts = urlsplit(value)
        if "X-Amz-Signature=" in parts.query:
            return urlunsplit((parts.scheme, parts.netloc, parts.path, "", parts.fragment))
    return value


def digest(value):
    return hashlib.sha256(json.dumps(normalized(value), sort_keys=True,
        separators=(",", ":"), default=str).encode()).hexdigest()


@pytest.fixture
def booking_list_data(external, monkeypatch, image_urls):
    ctx = external
    # Freeze business time, never authentication time or SDK credentials.
    for name in ("customer_rentals", "rentals", "rental_common", "readmodels", "handover",
                 "availability", "receipt", "customer_qr"):
        monkeypatch.setattr("app." + name + ".now", lambda: AT)
    ctx["app"].state.images = image_urls
    ctx["app"].state.handover_media = SimpleNamespace(url=lambda key: "https://example.invalid/media", close=lambda: None)
    tables, db = ctx["tables"], ctx["db"]
    r, h, contracts = (db.table(name) for name in
        ("MSP_RESERVATION", "MSP_RENTAL_HANDOVER", "MSP_RENTAL_CONTRACT"))
    history, notices = db.table("MSP_RESERVATION_HISTORY"), db.table("MSP_RENTAL_NOTIFICATION")
    with ctx["engine"].begin() as c:
        spot = db.table("MSP_SPOT_MASTER")
        c.execute(spot.update().values(contract_start=date(2020, 1, 1), contract_end=date(2050, 1, 1)))
    seed = ctx["client"].post(BASE + "/request", headers=ctx["headers"], json=dict(
        spotMasterId="root", modelId="pending-model", startDate=str(DAY + timedelta(days=7)),
        returnDate=str(DAY + timedelta(days=9)), totalPrice=30, currency="USD", deliveryRequested=False))
    assert seed.status_code == 200, seed.text
    ident = seed.json()["reservationId"]
    req = SimpleNamespace(app=ctx["app"])
    with ctx["engine"].begin() as c:
        base = dict(c.execute(select(r).where(r.c.reservation_id == ident)).mappings().one())
        c.execute(history.delete().where(history.c.reservation_id == ident))
        c.execute(notices.delete())
        c.execute(r.delete().where(r.c.reservation_id == ident))
        c.execute(tables["MSP_VEHICLE_MODEL"].update().values(model_image_key="models/synthetic-default.jpg"))
        c.execute(tables["MSP_RENTAL_VEHICLE"].update().where(
            tables["MSP_RENTAL_VEHICLE"].c.vehicle_id == "pending-vehicle-0").values(
                vehicle_image_key="vehicles/synthetic-actual.jpg"))
        c.execute(tables["MSP_VEHICLE_STATUS"].update().values(status_changed_at=AT))

        def reservation(ident, status="REQUESTED", *, offset=10, vehicle="pending-vehicle-1", **criteria):
            day = DAY + timedelta(days=offset)
            rule = copy.deepcopy(base["required_criteria_json"])
            rule.update(requestedVehicleId="pending-vehicle-1", **criteria)
            rule["availabilityRequest"].update(startDate=str(day), returnDate=str(day + timedelta(days=2)))
            data = {**base, "reservation_id": ident, "start_datetime": midnight(req, day),
                "end_datetime": midnight(req, day + timedelta(days=2)), "reservation_status": status,
                "assigned_vehicle_id": vehicle,
                "vehicle_assignment_status": "PROVISIONAL" if status in ("APPROVED", "HANDED_OVER", "RETURNED")
                    else "SOFT_HOLD" if status == "REQUESTED" else "RELEASED",
                "required_criteria_json": rule, "created_at": AT, "updated_at": AT}
            c.execute(r.insert().values(**data))
            return data

        def handover(ident, rid, *, price=95, deposit=20, status="CANCELED", offset=10,
                     age=0, vehicle="pending-vehicle-1", **kw):
            day = DAY + timedelta(days=offset)
            c.execute(h.insert().values(handover_id=ident, reservation_id=rid,
                uid_token="pending-user-0", spot_master_id="root", vehicle_id=vehicle,
                final_price=price, deposit_amount=deposit, start_date=day,
                return_date=day + timedelta(days=2), handover_status=status,
                created_at=AT + timedelta(seconds=age), updated_at=AT, **kw))

        reservation("list-pending")
        reservation("list-active", "APPROVED", offset=30)
        handover("h-active", "list-active", status="NOT_STARTED", offset=30)
        handover("h-active-newer-canceled", "list-active", price=88, deposit=5, age=30, offset=30)
        reservation("list-pointer", "REJECTED", handoverId="h-pointer-old")
        handover("h-pointer-old", "list-pointer")
        handover("h-pointer-new", "list-pointer", price=88, deposit=5, age=1)
        reservation("list-invalid-pointer", "REJECTED", handoverId="h-not-in-this-booking")
        handover("h-invalid-existing", "list-invalid-pointer", price=88)
        reservation("list-latest", "REJECTED")
        handover("h-latest-a", "list-latest", price=80)
        handover("h-latest-z", "list-latest", price=90, deposit=None)
        reservation("list-legacy")
        legacy = copy.deepcopy(base["required_criteria_json"])
        legacy.pop("handoverFlowVersion", None)
        c.execute(r.update().where(r.c.reservation_id == "list-legacy").values(required_criteria_json=legacy))
        handover("h-legacy", "list-legacy", price=88)
        reservation("list-rental", "HANDED_OVER", offset=-1, vehicle="pending-vehicle-0",
                    paymentMethod="PAYPAL", handoverId="h-rental-new")
        handover("h-rental-origin", "list-rental", price=75, deposit=10, offset=-1, vehicle="pending-vehicle-0")
        handover("h-rental-new", "list-rental", price=95, status="NOT_STARTED", offset=-1, vehicle="pending-vehicle-0")
        reservation("list-returned", "RETURNED", offset=-7)
        handover("h-returned", "list-returned", status="STARTED", deposit=None, offset=-7)
        reservation("list-paypal", "APPROVED", offset=60, paymentMethod="PAYPAL")
        handover("h-paypal", "list-paypal", price=120, status="NOT_STARTED", offset=60)
        c.execute(history.insert(), [dict(reservation_id="list-paypal", event_type="APPROVED", created_at=AT + timedelta(days=i))
                                    for i in (-1, 0)])
        reservation("list-ready", "APPROVED", offset=0, vehicle="pending-vehicle-2")
        handover("h-ready", "list-ready", status="READY", offset=0, vehicle="pending-vehicle-2",
            assigned_admin_id="primary", customer_status="CONFIRMED", admin_status="CONFIRMED",
            signature_status="COMPLETED", submitted_at=AT, signature_completed_at=AT,
            media_state_json={"EXTRA_PHOTO": {"status": "READY"}, "VEHICLE_VIDEO": {"status": "READY"}})
        for i in range(55):
            reservation("list-bulk-" + str(i).zfill(3), offset=100 + i * 3)
        for i in range(8):
            reservation("list-done-" + str(i).zfill(3), "REJECTED", offset=-20 - i)
        reservation("list-other-user")
        c.execute(r.update().where(r.c.reservation_id == "list-other-user").values(uid_token="pending-user-1"))
        reservation("list-foreign")
        c.execute(r.update().where(r.c.reservation_id == "list-foreign").values(spot_master_id="foreign"))
        for ident, rid, hid, status, offset, end in (
                ("contract-rental", "list-rental", "h-rental-origin", "ON_RENT", -1, None),
                ("contract-returned", "list-returned", "h-returned", "RETURNED", -7, AT - timedelta(days=5)),
                ("contract-walkin", None, None, "RETURNED", -9, AT - timedelta(days=7))):
            c.execute(contracts.insert().values(rental_contract_id=ident, reservation_id=rid,
                handover_id=hid, vehicle_id="pending-vehicle-0" if status == "ON_RENT" else "pending-vehicle-1",
                uid_token="pending-user-0", pickup_spot_master_id="root", planned_end_date=DAY + timedelta(days=offset+2),
                contract_status=status, actual_start_time=AT + timedelta(days=offset), actual_end_time=end,
                created_at=AT, updated_at=AT))
        c.execute(tables["MSP_VEHICLE_STATUS"].update().where(
            tables["MSP_VEHICLE_STATUS"].c.vehicle_id == "pending-vehicle-0").values(status="ON_RENT"))
        p = db.table("MSP_RENTAL_PAYMENT")
        for pid, rid, cid, status, env, age in (
                (101, "list-paypal", None, "PAID", "SANDBOX", -2),
                (102, "list-paypal", None, "CREATED", "SANDBOX", -1),
                (103, "list-paypal", None, "PAID", "LIVE", 0),
                (201, None, "contract-rental", "PAID", "SANDBOX", -1),
                (202, "list-rental", None, "PAID", "SANDBOX", -2),
                (203, "list-rental", None, "PAID", "LIVE", 0)):
            c.execute(p.insert().values(payment_id=pid, reservation_id=rid, rental_contract_id=cid,
                payment_environment=env, payment_status=status, total_price=90, currency="USD",
                paid_at=AT + timedelta(days=age) if status == "PAID" else None,
                created_at=AT + timedelta(days=age), updated_at=AT))
    ctx["fcm"].notifications.clear()
    return ctx


def cases(ctx, signin):
    queries = []
    for kind in ("ongoing", "completed"):
        for page, size in ((1, 4), (2, 4), (1, 50), (99, 4)):
            queries.append((f"customer-{kind}-{page}-{size}", "GET",
                f"{BASE}/{kind}?page={page}&pageSize={size}", None, ctx["headers"]))
    for rid in ("list-active", "list-pointer", "list-invalid-pointer", "list-latest", "list-legacy", "list-rental", "list-returned", "list-paypal", "list-ready"):
        queries.append(("customer-detail-" + rid, "GET", BASE + "/reservations/" + rid, None, ctx["headers"]))
    for body in ({"page": 1, "pageSize": 50}, {"page": 2, "pageSize": 4}, {"page": 99, "pageSize": 4},
                 {"page": 1, "pageSize": 50, "reservationStatus": "REQUESTED"},
                 {"page": 1, "pageSize": 50, "keyword": "PENDING-0"}):
        queries.append(("admin-" + json.dumps(body, sort_keys=True), "POST", "/nadreego/booking/select", body, ctx["admin"]))
    for rid in ("list-active", "list-pointer", "list-invalid-pointer", "list-latest", "list-legacy", "list-rental", "list-paypal", "list-ready"):
        queries.append(("admin-detail-" + rid, "POST", "/nadreego/booking/select",
            {"bookedNo": "BO" + rid, "page": 1, "pageSize": 50}, ctx["admin"]))
    for role in ("general", "outsider"):
        queries.append(("admin-role-" + role, "POST", "/nadreego/booking/select", {"page": 1, "pageSize": 50}, signin(role)))
    queries.append(("customer-other-owner", "GET", BASE + "/reservations/list-active", None,
        {"Authorization": "Bearer " + sign_user_access(ctx["settings"], "pending-user-1")}))
    queries.append(("customer-unauthenticated", "GET", BASE + "/ongoing", None, {}))
    queries.append(("admin-unauthenticated", "POST", "/nadreego/booking/select", {"page": 1, "pageSize": 50}, {}))
    return queries


def test_full_before_after_http_contract(booking_list_data, signin):
    ctx = booking_list_data
    observed, bodies = {}, {}
    # Sign-in is deliberately outside the read-only state comparison.
    matrix = cases(ctx, signin)
    with ctx["engine"].connect() as c:
        before = {n: digest([dict(row) for row in c.execute(select(t)).mappings()]) for n, t in ctx["tables"].items()}
    for label, method, path, body, headers in matrix:
        response = ctx["client"].request(method, path, headers=headers, **({"json": body} if body else {}))
        parsed = response.json()
        observed[label] = {"httpStatus": response.status_code, "sha256": digest(parsed)}
        bodies[label] = normalized(parsed)
    observed["openapi"] = {"httpStatus": 200, "sha256": digest(ctx["app"].openapi())}
    with ctx["engine"].connect() as c:
        after = {n: digest([dict(row) for row in c.execute(select(t)).mappings()]) for n, t in ctx["tables"].items()}
    assert before == after, "List reads must preserve all seeded business tables"
    capture = os.environ.get("BOOKING_GOLDEN_CAPTURE")
    if capture:
        target = Path(capture)
        target.write_text(json.dumps({"baselineCommit": "ee1985cdd045ad7149b720250a99dd48d7927b46", "cases": observed}, indent=2) + "\n")
        target.chmod(0o600)
        raw = target.with_suffix(".responses.private.json")
        raw.write_text(json.dumps(bodies, indent=2))
        raw.chmod(0o600)
    else:
        expected = json.loads(GOLDEN.read_text())["cases"]
        assert observed == expected, "Full response contract differs from pre-optimization source"
    # Assert selected high-risk values independently of the complete golden.
    detail = lambda rid: bodies["customer-detail-" + rid]["item"]
    assert detail("list-active")["finalPrice"] == 95
    assert detail("list-pointer")["finalPrice"] == 95
    assert detail("list-invalid-pointer")["finalPrice"] is None
    assert detail("list-latest")["finalPrice"] == 90 and detail("list-latest")["depositAmount"] == 0
    assert detail("list-legacy")["finalPrice"] is None
    assert detail("list-rental")["finalPrice"] == 75
    assert detail("list-rental")["payment"]["paymentId"] == 202
    assert detail("list-paypal")["payment"]["paymentId"] == 102
    assert bodies["admin-detail-list-paypal"]["items"][0]["payment"]["paymentId"] == 101
    assert bodies["admin-detail-list-rental"]["items"][0]["payment"]["paymentId"] == 201
    assert bodies["customer-other-owner"]["errorCode"] == "RESERVATION_NOT_FOUND"
    assert observed["customer-unauthenticated"]["httpStatus"] == 401
    assert observed["admin-unauthenticated"]["httpStatus"] == 401
    assert bodies["admin-detail-list-ready"]["items"][0]["canHandOver"] is True
    for label in ("customer-ongoing-1-50", "customer-completed-1-50"):
        assert all(item.get("form") is None for item in bodies[label]["items"])
    assert all(item.get("form") is None for item in bodies['admin-{"page": 1, "pageSize": 50}']["items"])
    assert not ctx["fcm"].notifications


def test_page_query_count_is_bounded(booking_list_data):
    if os.environ.get("BOOKING_GOLDEN_CAPTURE"):
        pytest.skip("Pre-optimization source is expected to contain N+1 reads")
    ctx, counts = booking_list_data, []
    current = {"count": None}
    def count(conn, cursor, statement, parameters, context, many):
        if current["count"] is not None:
            current["count"] += 1
    event.listen(ctx["engine"], "before_cursor_execute", count)
    try:
        for kind in ("customer", "admin"):
            measured = []
            for size in (1, 50):
                current["count"] = 0
                response = (ctx["client"].get(BASE + f"/ongoing?pageSize={size}", headers=ctx["headers"])
                    if kind == "customer" else ctx["client"].post("/nadreego/booking/select", headers=ctx["admin"],
                        json={"page": 1, "pageSize": size}))
                measured.append(current["count"])
                current["count"] = None
                assert response.status_code == 200, response.text
            counts.append((kind, measured))
            # Fifty records must not add one payment/handover read per record.
            assert measured[1] <= measured[0] + 15, (kind, measured)
            assert measured[1] < 65, (kind, measured)
    finally:
        event.remove(ctx["engine"], "before_cursor_execute", count)
