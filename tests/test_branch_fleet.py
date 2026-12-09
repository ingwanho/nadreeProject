from datetime import date, datetime
import re

import pytest
from sqlalchemy import event

from test_nadri_flow import prepare_rental_schema


API = "/nadreego/organizations/fleet"


def test_separate_fleet_page_is_english_login_first_and_uses_admin_auth(client):
    response = client.get("/branch-fleet")
    assert response.status_code == 200
    assert '<html lang="en">' in response.text
    assert 'id="dashboard" hidden' in response.text
    assert "/nadreego/admin/login" in response.text
    assert API in response.text
    assert "spot_master_id=" not in response.text
    assert "/rental-stats/api" not in response.text
    assert not re.search(r"[가-힣]", response.text)
    assert not re.search(r"\bstyle\s*=", response.text, re.I)
    assert "__NONCE__" not in response.text
    assert "frame-ancestors 'none'" in response.headers["content-security-policy"]
    assert response.headers["cache-control"] == "no-store"


@pytest.fixture
def fleet_setup(setup):
    tables = prepare_rental_schema(setup)
    spots = setup["db"].table("MSP_SPOT_MASTER")
    with setup["engine"].begin() as connection:
        connection.execute(spots.insert(), [
            dict(spot_master_id="grandchild", contract_id="CT1", org_id="root", unit_code="CT1-ORG01-SP01-SP01", unit_name="Grandchild", is_active=0),
            dict(spot_master_id="empty", contract_id="CT1", org_id="root", unit_code="CT1-ORG01-SP02", unit_name="Empty", is_active=1),
            dict(spot_master_id="other-org", contract_id="CT1", org_id="other", unit_code="CT1-ORG01-X", unit_name="Other", is_active=1),
            dict(spot_master_id="other-contract", contract_id="CT2", org_id="root", unit_code="CT1-ORG01-Y", unit_name="Other contract", is_active=1),
        ])
        for ident, spot, active, enabled, status in [
            ("available", "root", 1, 1, "AVAILABLE"),
            ("inactive", "root", 0, 0, "DISABLED"),
            ("on-rent", "child", 1, 1, "ON_RENT"),
            ("maintenance", "child", 1, 0, "MAINTENANCE"),
            ("grand", "grandchild", 1, 1, "AVAILABLE"),
            ("sibling", "sibling", 1, 1, "AVAILABLE"),
            ("other-org", "other-org", 1, 1, "AVAILABLE"),
            ("other-contract", "other-contract", 1, 1, "AVAILABLE"),
            ("foreign", "foreign", 1, 1, "AVAILABLE"),
        ]:
            connection.execute(tables["MSP_VEHICLE"].insert().values(vehicle_id=ident, plate_number=ident, is_active=active))
            connection.execute(tables["MSP_RENTAL_VEHICLE"].insert().values(vehicle_id=ident, model_id="fleet-model", rental_enabled=enabled))
            connection.execute(tables["MSP_VEHICLE_SPOT_HISTORY"].insert().values(vehicle_id=ident, spot_master_id=spot))
            connection.execute(tables["MSP_VEHICLE_STATUS"].insert().values(vehicle_id=ident, status=status,
                maintenance_until=date(2099, 1, 1) if status == "MAINTENANCE" else None,
                status_changed_at=datetime(2026, 1, 1)))
        # An older released assignment is not owned by its old branch.
        connection.execute(tables["MSP_VEHICLE_SPOT_HISTORY"].insert().values(
            vehicle_id="on-rent", spot_master_id="root", released_at=datetime(2026, 1, 1)))
        # RiderLog-only records without a Nadree rental registration are excluded.
        connection.execute(tables["MSP_VEHICLE"].insert().values(vehicle_id="non-rental", plate_number="non-rental", is_active=1))
        connection.execute(tables["MSP_VEHICLE_SPOT_HISTORY"].insert().values(vehicle_id="non-rental", spot_master_id="root"))
    return setup, tables


def test_fleet_requires_actual_admin_session_before_database_access(fleet_setup):
    setup, _ = fleet_setup
    statements = []
    def record(*args):
        statements.append(args[2])
    event.listen(setup["engine"], "before_cursor_execute", record)
    try:
        response = setup["client"].get(API)
    finally:
        event.remove(setup["engine"], "before_cursor_execute", record)
    assert response.status_code == 401
    assert response.json()["errorCode"] == "AUTH_REQUIRED"
    assert statements == []


def test_fleet_includes_descendants_zero_branches_and_direct_counts_without_writes(fleet_setup, signin):
    setup, _ = fleet_setup
    headers = signin()
    statements = []
    def record(*args):
        statements.append(args[2])
    event.listen(setup["engine"], "before_cursor_execute", record)
    try:
        response = setup["client"].get(API, headers=headers)
    finally:
        event.remove(setup["engine"], "before_cursor_execute", record)
    assert response.status_code == 200
    result = response.json()
    assert result["spotCount"] == 4
    assert result["totalVehicles"] == 5
    assert {row["spotMasterId"]: row["vehicleCount"] for row in result["items"]} == {
        "root": 2, "child": 2, "grandchild": 1, "empty": 0}
    assert next(row for row in result["items"] if row["spotMasterId"] == "grandchild")["isActive"] is False
    assert result["spotName"] == "root"
    assert result["unitCode"] == "CT1-ORG01"
    assert next(row for row in result["items"] if row["spotMasterId"] == "grandchild")["spotName"] == "Grandchild"
    assert not any(key in response.text for key in ("plateNumber", "vehicleId", "uidToken", "password", "customerName"))
    assert sum("MSP_VEHICLE_SPOT_HISTORY" in sql for sql in statements) == 2
    assert all(sql.lstrip().upper().startswith("SELECT") for sql in statements)


def test_login_primary_branch_drives_scope_and_ignores_supplied_branch_id(fleet_setup, signin):
    setup, _ = fleet_setup
    headers = signin("outsider")
    result = setup["client"].get(API, headers=headers, params={"spot_master_id": "root"}).json()
    assert result["spotMasterId"] == "foreign"
    assert result["spotCount"] == 1
    assert result["totalVehicles"] == 1
    assert {row["spotMasterId"] for row in result["items"]} == {"foreign"}


def test_child_admin_sees_only_own_subtree_and_empty_branch_has_zero(fleet_setup, signin):
    setup, _ = fleet_setup
    admins = setup["db"].table("MSP_ADMIN")
    scope = setup["db"].table("MSP_ADMIN_SPOT_SCOPE")
    with setup["engine"].begin() as connection:
        connection.execute(admins.update().where(admins.c.admin_id == "general").values(primary_spot_master_id="child"))
        connection.execute(scope.update().where(scope.c.admin_id == "general").values(spot_master_id="child"))
    result = setup["client"].get(API, headers=signin("general")).json()
    assert result["spotCount"] == 2
    assert result["totalVehicles"] == 3
    assert {row["spotMasterId"] for row in result["items"]} == {"child", "grandchild"}
    with setup["engine"].begin() as connection:
        connection.execute(admins.update().where(admins.c.admin_id == "general").values(primary_spot_master_id="empty"))
        connection.execute(scope.update().where(scope.c.admin_id == "general").values(spot_master_id="empty"))
    result = setup["client"].get(API, headers=signin("general")).json()
    assert result["spotCount"] == 1
    assert result["totalVehicles"] == 0
    assert result["items"][0]["vehicleCount"] == 0


@pytest.mark.parametrize("other_spot", ["root", "child", "foreign"])
def test_inconsistent_current_assignment_is_not_silently_double_counted(fleet_setup, signin, other_spot):
    setup, tables = fleet_setup
    headers = signin()
    with setup["engine"].begin() as connection:
        connection.execute(tables["MSP_VEHICLE_SPOT_HISTORY"].insert().values(vehicle_id="available", spot_master_id=other_spot))
    response = setup["client"].get(API, headers=headers)
    assert response.status_code == 409
    assert response.json()["errorCode"] == "VEHICLE_SPOT_INCONSISTENT"


def test_live_scope_revocation_and_account_deactivation_block_old_token(fleet_setup, signin):
    setup, _ = fleet_setup
    headers = signin("general")
    scope = setup["db"].table("MSP_ADMIN_SPOT_SCOPE")
    admins = setup["db"].table("MSP_ADMIN")
    with setup["engine"].begin() as connection:
        connection.execute(scope.delete().where(scope.c.admin_id == "general"))
    response = setup["client"].get(API, headers=headers)
    assert response.status_code == 403
    assert response.json()["errorCode"] == "SPOT_ACCESS_DENIED"
    with setup["engine"].begin() as connection:
        connection.execute(admins.update().where(admins.c.admin_id == "general").values(is_active=0))
    assert setup["client"].get(API, headers=headers).status_code == 401
