import json
import logging
from datetime import timedelta
from pathlib import Path
from types import SimpleNamespace

import pytest
from sqlalchemy import event

from app.rental_common import local_date, midnight
from app.errors import Problem
from app.security import now
from test_nadri_flow import prepare_rental_schema

PATH = "/api/v1/nadree/rental/availability"
GOLDEN = Path(__file__).parent / "fixtures" / "availability-before-optimization.json"
CASES = ("prices", "cc-range", "delivery", "ambiguous-delivery", "missing-location",
         "future-return", "early-return", "maintenance", "untracked", "overdue", "recovery",
         "requested", "started-handover", "duplicate-owner", "inconsistent-state", "closing-shop")


@pytest.fixture
def inventory(setup):
    tables = prepare_rental_schema(setup)
    req = SimpleNamespace(app=setup["app"])
    today = local_date(req, now())
    start = today + timedelta(days=7)
    with setup["engine"].begin() as c:
        for ident, cc in (("m125", 125), ("m350", 350), ("unowned", 125)):
            c.execute(tables["MSP_VEHICLE_MODEL"].insert().values(
                model_id=ident, brand="Test", model_name=ident, cc=cc,
                vehicle_type="SCOOTER", is_delivery_supported=1))
        c.execute(tables["MSP_RENTAL_TIER"].insert(), [
            dict(spot_master_id=None, tier_type="BASE", min_cc=0, max_cc=200, price=10),
            dict(spot_master_id=None, tier_type="BASE", min_cc=201, max_cc=1000, price=20),
            dict(spot_master_id="root", tier_type="BASIC", min_cc=100, max_cc=150, price=12)])
        for ident, spot, model, premium in (("basic", "root", "m125", None),
                ("premium", "root", "m125", 30), ("middle", "root", "m350", None),
                ("child-bike", "child", "m125", None)):
            c.execute(tables["MSP_VEHICLE"].insert().values(vehicle_id=ident, is_active=1))
            c.execute(tables["MSP_RENTAL_VEHICLE"].insert().values(
                vehicle_id=ident, model_id=model, plate_number_full=ident,
                price_type="PREMIUM" if premium else "BASIC", premium_daily_price=premium))
            c.execute(tables["MSP_VEHICLE_SPOT_HISTORY"].insert().values(vehicle_id=ident, spot_master_id=spot))
            c.execute(tables["MSP_VEHICLE_STATUS"].insert().values(vehicle_id=ident, status_changed_at=now()))
        c.execute(tables["MSP_RENTAL_USER"].insert().values(uid_token="test-customer"))
        regions, links = setup["db"].table("MSP_DELIVERY_REGION"), setup["db"].table("MSP_SPOT_DELIVERY_REGION")
        c.execute(regions.insert().values(delivery_region_id=1, country_code="ID", region_name="Test", region_level="AREA"))
        c.execute(links.insert().values(spot_master_id="root", delivery_region_id=1,
            is_delivery_enabled=1, start_delivery_fee=3, return_delivery_fee=4))
        rent = setup["db"].table("MSP_SPOT_RENT")
        c.execute(rent.update().where(rent.c.spot_master_id == "root").values(delivery_service_type="START_AND_RETURN"))
    return {**setup, "tables": tables, "request": req, "today": today, "start": start,
            "body": dict(startDate=str(start), returnDate=str(start + timedelta(days=2)),
                         minCc=0, maxCc=None, deliveryRequested=False)}


def scenario(ctx, case):
    t, db, start, req = ctx["tables"], ctx["db"], ctx["start"], ctx["request"]
    body = dict(ctx["body"])
    with ctx["engine"].begin() as c:
        state = t["MSP_VEHICLE_STATUS"]
        if case == "cc-range":
            body.update(minCc=126, maxCc=400)
        if case in ("delivery", "ambiguous-delivery"):
            body.update(deliveryRequested=True, deliveryRequestType="START_AND_RETURN",
                        pickupLocation="Test hotel", returnLocation="Test hotel")
            if case == "ambiguous-delivery":
                c.execute(db.table("MSP_DELIVERY_REGION").insert().values(
                    delivery_region_id=2, country_code="ID", region_name="Other", region_level="AREA"))
                c.execute(db.table("MSP_SPOT_DELIVERY_REGION").insert().values(
                    spot_master_id="root", delivery_region_id=2, is_delivery_enabled=1))
        if case == "missing-location":
            spot = db.table("MSP_SPOT_MASTER")
            c.execute(spot.update().where(spot.c.spot_master_id == "root").values(lat=None))
        if case == "closing-shop":
            rent = db.table("MSP_SPOT_RENT")
            c.execute(rent.update().where(rent.c.spot_master_id == "root").values(deletion_request_id="test-closing"))
        if case in ("future-return", "early-return", "overdue"):
            c.execute(state.update().where(state.c.vehicle_id == "basic").values(
                status="AVAILABLE" if case == "early-return" else "ON_RENT"))
            c.execute(t["MSP_RENTAL_CONTRACT"].insert().values(
                rental_contract_id="test-contract", vehicle_id="basic", uid_token="test-customer",
                pickup_spot_master_id="root", actual_start_time=midnight(req, ctx["today"]),
                actual_end_time=now() if case == "early-return" else None,
                planned_end_date=start + timedelta(days=2) if case == "early-return" else start - timedelta(days=1),
                contract_status="RETURNED" if case == "early-return" else "OVERDUE" if case == "overdue" else "ON_RENT"))
        if case in ("maintenance", "untracked"):
            c.execute(state.update().where(state.c.vehicle_id == "basic").values(
                status="MAINTENANCE" if case == "maintenance" else "UNTRACKED_RENT",
                **{"maintenance_until" if case == "maintenance" else "untracked_rent_until": start - timedelta(days=1)}))
        if case in ("requested", "started-handover", "recovery"):
            recovery = case == "recovery"
            begin = ctx["today"] - timedelta(days=3) if recovery else start
            c.execute(t["MSP_RESERVATION"].insert().values(
                reservation_id="test-reservation", uid_token="test-customer", spot_master_id="root", model_id="m125",
                assigned_vehicle_id=None if case == "requested" else "basic",
                vehicle_assignment_status="SOFT_HOLD" if case == "requested" else "PROVISIONAL",
                start_datetime=midnight(req, begin), end_datetime=midnight(req, begin + timedelta(days=2)),
                reservation_status="REQUESTED" if case == "requested" else "APPROVED",
                required_criteria_json={"priceType": "BASIC", "dailyPrice": 12, "handoverFlowVersion": 2}))
            if case == "started-handover":
                c.execute(db.table("MSP_RENTAL_HANDOVER").insert().values(
                    handover_id=1, reservation_id="test-reservation", uid_token="test-customer", spot_master_id="root",
                    vehicle_id="basic", final_price=36, start_date=start, return_date=start + timedelta(days=2),
                    customer_started_at=now(), handover_status="IN_PROGRESS"))
        if case == "duplicate-owner":
            c.execute(t["MSP_VEHICLE_SPOT_HISTORY"].insert().values(vehicle_id="basic", spot_master_id="foreign"))
        if case == "inconsistent-state":
            c.execute(state.update().where(state.c.vehicle_id == "basic").values(status="ON_RENT"))
    return body


@pytest.mark.parametrize("case", CASES)
def test_availability_preserves_contract_with_approved_only_occupancy(inventory, case):
    body = scenario(inventory, case)
    response = inventory["client"].post(PATH, json=body)
    # Pending links no longer consume capacity; all other golden cases stay unchanged.
    expected = json.loads(GOLDEN.read_text())["prices" if case == "requested" else case]
    assert {"status": response.status_code, "body": response.json()} == expected


def select_count(ctx, body):
    statements = []
    def record(conn, cursor, statement, parameters, context, executemany):
        if statement.lstrip().upper().startswith("SELECT"):
            statements.append(statement)
    event.listen(ctx["engine"], "before_cursor_execute", record)
    try:
        response = ctx["client"].post(PATH, json=body)
        assert response.status_code == 200, response.text
        return response.json(), len(statements)
    finally:
        event.remove(ctx["engine"], "before_cursor_execute", record)


def test_sql_count_drops_and_does_not_grow_with_unused_models(inventory):
    inventory["client"].post(PATH, json=inventory["body"])
    response, before = select_count(inventory, inventory["body"])
    assert before == 10  # Same fixture used 63 SELECTs before batching.
    with inventory["engine"].begin() as c:
        c.execute(inventory["tables"]["MSP_VEHICLE_MODEL"].insert(), [dict(
            model_id="unused-" + str(i), brand="Test", model_name="unused-" + str(i),
            cc=125, vehicle_type="SCOOTER") for i in range(50)])
    updated, after = select_count(inventory, inventory["body"])
    assert updated == response
    assert after == before


def test_sql_count_does_not_grow_with_owned_models(inventory):
    inventory["client"].post(PATH, json=inventory["body"])
    _, before = select_count(inventory, inventory["body"])
    tables = inventory["tables"]
    with inventory["engine"].begin() as c:
        for i in range(5):
            ident = "additional-" + str(i)
            c.execute(tables["MSP_VEHICLE_MODEL"].insert().values(
                model_id=ident, brand="Test", model_name=ident, cc=125, vehicle_type="SCOOTER"))
            c.execute(tables["MSP_VEHICLE"].insert().values(vehicle_id=ident, is_active=1))
            c.execute(tables["MSP_RENTAL_VEHICLE"].insert().values(vehicle_id=ident, model_id=ident, price_type="BASIC"))
            c.execute(tables["MSP_VEHICLE_SPOT_HISTORY"].insert().values(vehicle_id=ident, spot_master_id="root"))
            c.execute(tables["MSP_VEHICLE_STATUS"].insert().values(vehicle_id=ident, status_changed_at=now()))
    response, after = select_count(inventory, inventory["body"])
    assert len(response["items"]) == 8
    assert after == before


def test_new_request_reads_price_and_capacity_again(inventory):
    client, body = inventory["client"], inventory["body"]
    first = client.post(PATH, json=body).json()
    assert first["items"][0]["price"]["dailyFrom"] == 12
    with inventory["engine"].begin() as c:
        tiers = inventory["tables"]["MSP_RENTAL_TIER"]
        c.execute(tiers.update().where(tiers.c.spot_master_id == "root").values(price=15))
        vehicles = inventory["tables"]["MSP_RENTAL_VEHICLE"]
        c.execute(vehicles.update().where(vehicles.c.vehicle_id == "premium").values(rental_enabled=0))
    second = client.post(PATH, json=body).json()
    assert second["items"][0]["price"]["dailyFrom"] == 15
    assert second["items"][0]["price"]["dailyTo"] == 15


@pytest.mark.parametrize("failure", [False, True])
def test_metrics_log_success_and_errors_without_payload(inventory, caplog, monkeypatch, failure):
    if failure:
        def timeout(*args, **kwargs):
            raise Problem(503, "AVAILABILITY_CHECK_TIMEOUT")
        monkeypatch.setattr("app.customer_rentals.compute_assignment", timeout)
    with caplog.at_level(logging.INFO, logger="uvicorn.error"):
        response = inventory["client"].post(PATH, json=inventory["body"])
    assert response.status_code == (503 if failure else 200)
    messages = [r.getMessage() for r in caplog.records if r.getMessage().startswith("availability_search ")]
    assert len(messages) == 1
    message = messages[0]
    assert ("outcome=error" if failure else "outcome=success") in message
    assert "sql_count=10" in message
    assert ("assignment_count=1" if failure else "assignment_count=4") in message
    assert all(field in message for field in ("total_ms=", "sql_ms=", "assignment_ms=", "items="))
    assert not any(value in message for value in ("SELECT", "Test hotel", "test-customer", "root", "m125"))


def test_skipped_delivery_model_does_not_raise_fleet_error(inventory):
    body = scenario(inventory, "delivery")
    with inventory["engine"].begin() as c:
        model = inventory["tables"]["MSP_VEHICLE_MODEL"]
        c.execute(model.update().where(model.c.model_id == "m125").values(is_delivery_supported=0))
        c.execute(inventory["tables"]["MSP_VEHICLE_SPOT_HISTORY"].insert().values(
            vehicle_id="basic", spot_master_id="foreign"))
    response = inventory["client"].post(PATH, json=body)
    assert response.status_code == 200, response.text
    assert [item["modelId"] for item in response.json()["items"]] == ["m350"]
