from datetime import date, timedelta
from types import SimpleNamespace
import uuid

from cryptography.fernet import Fernet
from pydantic import SecretStr
import pytest
from sqlalchemy import CheckConstraint, MetaData, Table, func, select
from sqlalchemy.exc import IntegrityError

from app.migrate import apply_operation, migration_plan
from app.rental_schema import metadata
from app.rental_common import local_date
from app.security import now
from test_external_reservations import external, during_period, row
from test_handover_v2 import MediaDouble, begin, claim, command, start_rent, submit_form, video
from test_pending_reservation_approval import pending_bookings

BASE = "/api/v1/nadree/rental"


@pytest.fixture
def pending(external):
    ctx = external
    ctx["settings"].handover_encrypt_key = SecretStr(Fernet.generate_key().decode())
    ctx["app"].state.handover_media = MediaDouble()
    ctx["rid"] = ctx["request_booking"](0, legacy=False)["reservationId"]
    ctx["approval"] = {"bookedNo": "BO" + ctx["rid"], "action": "APPROVE", "finalPrice": 95}
    return ctx


def approve(ctx, **fields):
    return ctx["client"].post("/nadreego/booking/action", headers=ctx["admin"], json={**ctx["approval"], **fields})


@pytest.mark.parametrize("amount,total", [(None, 95), (0, 0), (20, 95), (95, 95), (2147483647, 2147483647)])
def test_approval_total_includes_deposit_and_is_returned_in_details(pending, amount, total):
    ctx = pending
    ctx["approval"]["finalPrice"] = total
    result = approve(ctx, **({} if amount is None else {"depositAmount": amount}))
    assert result.status_code == 200, result.text
    data = result.json()["data"]
    expected = amount or 0
    assert data["depositAmount"] == expected and data["finalPrice"] == total
    h = ctx["db"].table("MSP_RENTAL_HANDOVER")
    with ctx["engine"].connect() as conn:
        saved = conn.execute(select(h).where(h.c.handover_id == data["handoverId"])).mappings().one()
        assert saved["deposit_amount"] == expected and saved["final_price"] == total
        assert conn.scalar(select(func.count()).select_from(ctx["tables"]["MSP_RENTAL_PAYMENT"])) == 0
    for path, headers in [(BASE + "/reservations/" + ctx["rid"], ctx["headers"]),
            (BASE + "/handovers/" + data["handoverId"], ctx["headers"]),
            ("/nadreego/handovers/" + data["handoverId"], ctx["admin"])]:
        detail = ctx["client"].get(path, headers=headers)
        assert detail.status_code == 200, detail.text
        assert detail.json()["item"]["depositAmount"] == expected
        assert detail.json()["item"]["finalPrice"] - detail.json()["item"]["depositAmount"] == total - expected
        if "price" in detail.json()["item"]:
            assert detail.json()["item"]["price"]["finalTotal"] == total
    repeated = approve(ctx, **({} if amount is None else {"depositAmount": amount}))
    assert repeated.status_code == 200 and repeated.json()["data"]["handoverId"] == data["handoverId"]
    if total:
        changed = approve(ctx, depositAmount=0 if expected else 1)
        assert changed.status_code == 409 and changed.json()["errorCode"] == "DEPOSIT_AMOUNT_ALREADY_CONFIRMED"
    if expected:
        assert approve(ctx).json()["errorCode"] == "DEPOSIT_AMOUNT_ALREADY_CONFIRMED"


@pytest.mark.parametrize("amount", [-1, 1.5, "100", True, 96, 2147483648])
def test_invalid_deposit_does_not_approve_or_create_handover(pending, amount):
    ctx = pending
    response = approve(ctx, depositAmount=amount)
    assert response.status_code == 422 and response.json()["errorCode"] == "INVALID_INPUT"
    assert row(ctx, ctx["rid"])["reservation_status"] == "REQUESTED"
    with ctx["engine"].connect() as conn:
        assert conn.scalar(select(func.count()).select_from(ctx["db"].table("MSP_RENTAL_HANDOVER"))) == 0


@pytest.mark.parametrize("action", ["REJECT", "CANCEL"])
def test_deposit_is_not_accepted_on_non_approval_actions(pending, action):
    response = approve(pending, action=action, depositAmount=0)
    assert response.status_code == 422


def test_legacy_unknown_deposit_is_preserved(pending):
    ctx = pending
    data = approve(ctx).json()["data"]
    h = ctx["db"].table("MSP_RENTAL_HANDOVER")
    with ctx["engine"].begin() as conn:
        conn.execute(h.update().where(h.c.handover_id == data["handoverId"]).values(deposit_amount=None))
    repeated = approve(ctx)
    assert repeated.status_code == 200 and repeated.json()["data"]["depositAmount"] == 0
    detail = ctx["client"].get(BASE + "/reservations/" + ctx["rid"], headers=ctx["headers"])
    assert detail.json()["item"]["depositAmount"] == 0
    assert approve(ctx, depositAmount=20).json()["errorCode"] == "DEPOSIT_AMOUNT_ALREADY_CONFIRMED"
    with ctx["engine"].connect() as conn:
        assert conn.scalar(select(h.c.deposit_amount).where(h.c.handover_id == data["handoverId"])) is None


def test_deposit_survives_rejected_change_and_vehicle_replacement(pending, monkeypatch):
    ctx = pending
    approved = approve(ctx, depositAmount=20)
    ctx["hid"] = approved.json()["data"]["handoverId"]
    at = during_period(ctx, ctx["rid"], monkeypatch)
    monkeypatch.setattr("app.handover.now", lambda: at)
    begin(ctx)
    claim(ctx)
    submit_form(ctx)
    proposal = {"action": "PROPOSE_CHANGES", "changes": {"passportNumber": "TEST-CHANGE"}, "reason": "Please confirm"}
    assert command(ctx, "/review", proposal, admin=True).status_code == 200
    rejected = command(ctx, "/changes/respond", {"decision": "REJECT"})
    assert rejected.status_code == 200, rejected.text
    ctx["hid"] = rejected.json()["item"]["restartHandoverId"]
    restarted = begin(ctx)
    assert restarted.json()["item"]["depositAmount"] == 20
    path = "/nadreego/booking/BO" + ctx["rid"]
    options = ctx["client"].get(path + "/replacement-vehicles", headers=ctx["admin"]).json()
    replacement = ctx["client"].patch(path + "/vehicle", headers=ctx["admin"], json={
        "vehicleId": options["items"][0]["vehicleId"], "expectedVehicleId": options["assignedVehicleId"],
        "expectedUpdatedAt": options["reservationUpdatedAt"], "reason": "Test replacement"})
    assert replacement.status_code == 200, replacement.text
    assert replacement.json()["depositAmount"] == 20 and replacement.json()["finalPrice"] == 95


def test_started_rental_preserves_total_including_deposit(pending, monkeypatch):
    ctx = pending
    ctx["hid"] = approve(ctx, depositAmount=20).json()["data"]["handoverId"]
    at = during_period(ctx, ctx["rid"], monkeypatch)
    monkeypatch.setattr("app.handover.now", lambda: at)
    begin(ctx)
    claim(ctx)
    submit_form(ctx)
    video(ctx)
    assert command(ctx, "/signature/complete").status_code == 200
    assert command(ctx, "/review", {"action": "CONFIRM"}, admin=True).status_code == 200
    started = start_rent(ctx)
    assert started.status_code == 200, started.text
    assert started.json()["data"]["depositAmount"] == 20
    assert start_rent(ctx).json()["data"]["depositAmount"] == 20
    detail = ctx["client"].get(BASE + "/reservations/" + ctx["rid"], headers=ctx["headers"]).json()["item"]
    assert detail["depositAmount"] == 20 and detail["price"]["finalTotal"] == 95
    cid = started.json()["data"]["rentalContractId"]
    returned = ctx["client"].post("/nadreego/vehicle/return", headers=ctx["admin"], json={
        "qrCode": ctx["qrs"][row(ctx, ctx["rid"])["assigned_vehicle_id"]]})
    assert returned.status_code == 200, returned.text
    customer = ctx["client"].get(BASE + "/completed", headers=ctx["headers"]).json()["items"][0]
    contract = ctx["client"].get(BASE + "/contracts/" + cid, headers=ctx["headers"]).json()["item"]
    admin = ctx["client"].post("/nadreego/booking/select", headers=ctx["admin"], json={
        "bookedNo": "BO" + ctx["rid"], "page": 1, "pageSize": 10}).json()["items"][0]
    for record in [customer, contract, admin]:
        assert record["finalPrice"] == 95 and record["depositAmount"] == 20
        assert record["finalPrice"] - record["depositAmount"] == 75


def test_legacy_booking_does_not_silently_discard_deposit(external):
    ctx = external
    ident = ctx["request_booking"](0)["reservationId"]
    result = ctx["client"].post("/nadreego/booking/action", headers=ctx["admin"], json={
        "bookedNo": "BO" + ident, "action": "APPROVE", "depositAmount": 100})
    assert result.status_code == 422
    assert row(ctx, ident)["reservation_status"] == "REQUESTED"


def test_onsite_request_approval_also_accepts_deposit(external):
    ctx = external
    today = local_date(SimpleNamespace(app=ctx["app"]), now())
    body = {"vehicleId": next(iter(ctx["qrs"])), "returnDate": str(today + timedelta(days=1))}
    quote = ctx["client"].post(BASE + "/onsite/quote", headers=ctx["headers"], json=body)
    assert quote.status_code == 200, quote.text
    request = ctx["client"].post(BASE + "/onsite/requests", headers=ctx["headers"], json={
        **body, "quoteToken": quote.json()["quoteToken"], "clientRequestId": str(uuid.uuid4())})
    assert request.status_code == 200, request.text
    ident = request.json()["item"]["reservationId"]
    result = ctx["client"].post("/nadreego/booking/action", headers=ctx["admin"], json={
        "bookedNo": "BO" + ident, "action": "APPROVE", "finalPrice": 95, "depositAmount": 20})
    assert result.status_code == 200, result.text
    assert result.json()["data"]["depositAmount"] == 20


def test_deposit_migration_preserves_existing_rows_and_is_repeatable(setup):
    older = MetaData()
    h = metadata.tables["MSP_RENTAL_HANDOVER"].to_metadata(older)
    h._columns.remove(h.c.deposit_amount)
    for constraint in list(h.constraints):
        if isinstance(constraint, CheckConstraint) and constraint.name == "ck_handover_deposit":
            h.constraints.remove(constraint)
    for name, table in metadata.tables.items():
        if name != h.name:
            table.to_metadata(older)
    older.create_all(setup["engine"])
    with setup["engine"].begin() as conn:
        conn.execute(h.insert().values(handover_id="historical", reservation_id="historical-r", uid_token="old-user",
            spot_master_id="root", vehicle_id="old-bike", final_price=25, start_date=date(2026, 12, 2), return_date=date(2026, 12, 3)))
    plan = [op for op in migration_plan(setup["db"]) if 'deposit_amount' in op[0]]
    assert len(plan) == 1
    with setup["engine"].begin() as conn:
        for label, sql, values in plan:
            apply_operation(conn, label, sql, values)
    migrated = Table(h.name, MetaData(), autoload_with=setup["engine"])
    with setup["engine"].connect() as conn:
        saved = conn.execute(select(migrated)).mappings().one()
        assert saved["deposit_amount"] is None and saved["final_price"] == 25
    assert not [op for op in migration_plan(setup["db"]) if 'deposit_amount' in op[0]]
    with pytest.raises(IntegrityError), setup["engine"].begin() as conn:
        conn.execute(migrated.update().values(deposit_amount=-1))
    with pytest.raises(IntegrityError), setup["engine"].begin() as conn:
        conn.execute(migrated.update().values(deposit_amount=26))


def test_explicit_null_deposit_normalizes_to_zero(pending):
    result = approve(pending, depositAmount=None)
    assert result.status_code == 200, result.text
    assert result.json()["data"]["depositAmount"] == 0
    assert approve(pending).status_code == 200


@pytest.mark.parametrize("amount", [None, 0])
def test_legacy_zero_deposit_is_compatible_and_reads_as_zero(external, amount):
    ctx = external
    ident = ctx["request_booking"](0)["reservationId"]
    result = ctx["client"].post("/nadreego/booking/action", headers=ctx["admin"], json={
        "bookedNo": "BO" + ident, "action": "APPROVE", "depositAmount": amount})
    assert result.status_code == 200, result.text
    detail = ctx["client"].get(BASE + "/reservations/" + ident, headers=ctx["headers"])
    assert detail.json()["item"]["depositAmount"] == 0


def test_cancel_preserves_confirmed_amounts_without_creating_refund(pending):
    ctx = pending
    data = approve(ctx, depositAmount=20).json()["data"]
    response = approve(ctx, action="CANCEL", finalPrice=None)
    assert response.status_code == 200, response.text
    detail = ctx["client"].get(BASE + "/reservations/" + ctx["rid"], headers=ctx["headers"])
    assert detail.json()["item"]["finalPrice"] == 95
    assert detail.json()["item"]["depositAmount"] == 20
    h = ctx["db"].table("MSP_RENTAL_HANDOVER")
    with ctx["engine"].connect() as conn:
        saved = conn.execute(select(h).where(h.c.handover_id == data["handoverId"])).mappings().one()
        assert saved["final_price"] == 95 and saved["deposit_amount"] == 20
        assert conn.scalar(select(func.count()).select_from(ctx["tables"]["MSP_RENTAL_PAYMENT"])) == 0
