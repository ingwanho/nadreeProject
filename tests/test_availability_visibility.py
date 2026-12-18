from types import SimpleNamespace
import uuid

import pytest
from sqlalchemy import select, update
from sqlalchemy.orm import Session

from app.customer_rentals import _availability_for
from app.rental_inputs import NadriAvailability
from app.security import now
from test_availability_optimization import inventory, PATH, select_count


HIDDEN_ROOT = "168c53cb-7d42-47ea-b5c4-33e5dd01753b"
HIDDEN_CHILD = "private-test-region"
HIDDEN_CODE = "CT1-PRIVATE"


def add_shop(ctx, ident, code, *, contract="CT1", org=HIDDEN_ROOT, name="Private test shop", level="region"):
    master = ctx["db"].table("MSP_SPOT_MASTER")
    with ctx["engine"].begin() as connection:
        row = dict(connection.execute(select(master).where(master.c.spot_master_id == "root")).mappings().one())
        row.update(spot_master_id=ident, contract_id=contract, org_id=org, unit_code=code,
                   unit_name=name, spot_name=None, hierarchy_level=level, spot_id=None)
        connection.execute(master.insert().values(**row))
        connection.execute(ctx["db"].table("MSP_SPOT_RENT").insert().values(spot_master_id=ident))
        tables = ctx["tables"]
        vehicle_id = str(uuid.uuid5(uuid.NAMESPACE_URL, "availability-visibility/" + ident))
        connection.execute(tables["MSP_VEHICLE"].insert().values(vehicle_id=vehicle_id, is_active=1))
        connection.execute(tables["MSP_RENTAL_VEHICLE"].insert().values(
            vehicle_id=vehicle_id, model_id="m125", plate_number_full="V-" + vehicle_id[:8], price_type="BASIC"))
        connection.execute(tables["MSP_VEHICLE_SPOT_HISTORY"].insert().values(vehicle_id=vehicle_id, spot_master_id=ident))
        connection.execute(tables["MSP_VEHICLE_STATUS"].insert().values(vehicle_id=vehicle_id, status_changed_at=now()))
    return vehicle_id


@pytest.fixture
def hidden_inventory(inventory):
    baseline, sql_count = select_count(inventory, inventory["body"])
    root_vehicle = add_shop(inventory, HIDDEN_ROOT, HIDDEN_CODE, level="org")
    add_shop(inventory, HIDDEN_CHILD, HIDDEN_CODE + "-R01")
    return {**inventory, "baseline": baseline, "baseline_sql": sql_count, "hidden_root_vehicle": root_vehicle}


def shop_ids(response):
    assert response.status_code == 200, response.text
    return {item["shopId"] for item in response.json()["items"]}


def test_designated_test_root_and_existing_child_are_omitted_without_changing_public_results(hidden_inventory):
    ctx = hidden_inventory
    result, sql_count = select_count(ctx, ctx["body"])
    assert result == ctx["baseline"]
    assert sql_count == ctx["baseline_sql"] == 10


def test_future_descendants_are_omitted_without_updating_the_exception(hidden_inventory):
    ctx = hidden_inventory
    assert ctx["client"].post(PATH, json=ctx["body"]).json() == ctx["baseline"]
    add_shop(ctx, "new-private-local", HIDDEN_CODE + "-R01-L01", level="local")
    result, sql_count = select_count(ctx, ctx["body"])
    assert result == ctx["baseline"]
    assert sql_count == ctx["baseline_sql"]


def test_similar_unit_code_is_not_a_descendant(hidden_inventory):
    ctx = hidden_inventory
    add_shop(ctx, "similar-prefix", HIDDEN_CODE + "2", level="org")
    ids = shop_ids(ctx["client"].post(PATH, json=ctx["body"]))
    assert "similar-prefix" in ids
    assert not ids & {HIDDEN_ROOT, HIDDEN_CHILD}


@pytest.mark.parametrize("contract,org", [("CT2", HIDDEN_ROOT), ("CT1", "another-organization")])
def test_same_code_prefix_in_another_contract_or_organization_is_preserved(hidden_inventory, contract, org):
    ctx = hidden_inventory
    add_shop(ctx, "unrelated-shop", HIDDEN_CODE + "-R99", contract=contract, org=org)
    assert "unrelated-shop" in shop_ids(ctx["client"].post(PATH, json=ctx["body"]))


@pytest.mark.parametrize("name", ["mailtest", "테스트계정"])
def test_public_shop_names_do_not_control_visibility(hidden_inventory, name):
    ctx = hidden_inventory
    add_shop(ctx, "public-namesake", "CT1-PUBLIC", org="public-namesake", name=name, level="org")
    response = ctx["client"].post(PATH, json=ctx["body"])
    assert "public-namesake" in shop_ids(response)
    assert next(item["spot"]["spotName"] for item in response.json()["items"]
                if item["shopId"] == "public-namesake") == name


def test_renaming_hidden_shops_does_not_publish_them(hidden_inventory):
    ctx = hidden_inventory
    table = ctx["db"].table("MSP_SPOT_MASTER")
    with ctx["engine"].begin() as connection:
        connection.execute(update(table).where(table.c.spot_master_id.in_([HIDDEN_ROOT, HIDDEN_CHILD])).values(
            unit_name="Renamed shop", org_name="Renamed organization"))
    assert ctx["client"].post(PATH, json=ctx["body"]).json() == ctx["baseline"]


def test_hidden_fleet_inconsistency_does_not_break_public_search(hidden_inventory):
    ctx = hidden_inventory
    state = ctx["tables"]["MSP_VEHICLE_STATUS"]
    with ctx["engine"].begin() as connection:
        connection.execute(update(state).where(state.c.vehicle_id == ctx["hidden_root_vehicle"]).values(status="ON_RENT"))
    assert ctx["client"].post(PATH, json=ctx["body"]).json() == ctx["baseline"]


def test_search_returns_an_empty_success_when_only_hidden_shops_have_inventory(hidden_inventory):
    ctx = hidden_inventory
    master = ctx["db"].table("MSP_SPOT_MASTER")
    with ctx["engine"].begin() as connection:
        connection.execute(update(master).where(master.c.spot_master_id.in_(
            ["root", "child", "sibling", "foreign"])).values(is_active=0))
    response = ctx["client"].post(PATH, json=ctx["body"])
    assert response.status_code == 200
    assert response.json()["status"] == "success"
    assert response.json()["items"] == []


def test_explicit_shop_business_quote_is_not_disabled_by_search_visibility(hidden_inventory):
    ctx = hidden_inventory
    request = SimpleNamespace(app=ctx["app"])
    with Session(ctx["engine"]) as session:
        items = _availability_for(request, session, NadriAvailability.model_validate(ctx["body"]),
                                  selected_spot=HIDDEN_ROOT, selected_model="m125")
    assert len(items) == 1
    assert items[0]["spot"]["spotMasterId"] == HIDDEN_ROOT
    assert items[0]["canRequest"] is True
    assert items[0]["price"]["dailyFrom"] == 10


def test_openapi_does_not_direct_testers_to_removed_seed_inventory(hidden_inventory):
    spec = hidden_inventory["client"].get("/openapi.json").json()
    old_root = "00000000-0000-4000-8000-000000000101"
    assert old_root not in spec["info"]["description"]
    assert old_root not in spec["paths"][PATH]["post"]["description"]
    assert "documentation examples do not guarantee" in spec["paths"][PATH]["post"]["description"]
