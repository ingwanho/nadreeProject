"""Assignment history stays atomic with actual shared membership changes."""
from datetime import datetime, timedelta

import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.admin_spot_history import record_assignment, release_assignments
from app.security import now


def histories(setup, admin_id=None):
    table = setup["db"].table("MSP_ADMIN_SPOT_HISTORY")
    query = select(table).order_by(table.c.history_id)
    if admin_id is not None:
        query = query.where(table.c.admin_id == admin_id)
    with setup["engine"].connect() as connection:
        return [dict(row) for row in connection.execute(query).mappings()]


def test_same_open_assignment_is_idempotent_and_access_types_remain_distinct(setup):
    at = datetime(2026, 1, 2, 3, 4, 5)
    with Session(setup["engine"]) as session, session.begin():
        assert record_assignment(setup["db"], session, "general", "root", assigned_at=at, assigned_by="primary")
        assert not record_assignment(setup["db"], session, "general", "root",
                                     assigned_at=at + timedelta(days=1), assigned_by="general2")
        assert record_assignment(setup["db"], session, "general", "root", access_type="accident",
                                 assigned_at=at, assigned_by="primary")
    rows = histories(setup, "general")
    assert len(rows) == 2
    assert {row["access_type"] for row in rows} == {"manage", "accident"}
    assert all(row["assigned_at"] == at and row["assigned_by"] == "primary" for row in rows)
    assert all(row["released_at"] is None for row in rows)


def test_release_preserves_closed_history_and_reassignment_appends_new_period(setup):
    assigned, released, reassigned = [datetime(2026, 1, day) for day in (1, 2, 3)]
    with Session(setup["engine"]) as session, session.begin():
        assert record_assignment(setup["db"], session, "general", "root", assigned_at=assigned)
        assert record_assignment(setup["db"], session, "general2", "root", assigned_at=assigned)
        assert release_assignments(setup["db"], session, "general", released_at=released, released_by="primary") == 1
    original = histories(setup, "general")[0]
    with Session(setup["engine"]) as session, session.begin():
        assert release_assignments(setup["db"], session, "general", released_at=reassigned) == 0
        assert record_assignment(setup["db"], session, "general", "root", assigned_at=reassigned)
    rows = histories(setup, "general")
    assert len(rows) == 2 and rows[0] == original
    assert rows[0]["released_at"] == released and rows[0]["released_by"] == "primary"
    assert rows[1]["assigned_at"] == reassigned and rows[1]["released_at"] is None
    assert histories(setup, "general2")[0]["released_at"] is None


def test_failed_membership_transaction_leaves_no_assignment_history(setup):
    scope = setup["db"].table("MSP_ADMIN_SPOT_SCOPE")
    with pytest.raises(RuntimeError), Session(setup["engine"]) as session, session.begin():
        session.execute(scope.insert().values(admin_id="general", spot_master_id="child", access_type="manage"))
        record_assignment(setup["db"], session, "general", "child", assigned_at=datetime(2026, 1, 1))
        raise RuntimeError("Isolated rollback")
    assert histories(setup, "general") == []
    with setup["engine"].connect() as connection:
        assert connection.execute(select(scope).where(scope.c.admin_id == "general", scope.c.spot_master_id == "child")).first() is None


def test_invite_signup_creates_one_assignment_for_the_actual_master(client, setup, signin):
    headers = signin()
    created = client.post("/api/v1/organizations/spots", headers=headers, json={
        "spot_name": "History branch", "unit_type": "spot", "parent_spot_id": "root",
        "email": "history-branch@example.com", "address": "Test address", "lat": -8.65, "lng": 115.2})
    assert created.status_code == 200, created.text
    branch = created.json()
    payload = {"loginId": "history-invite", "email": "history-invite@example.com", "password": "Test-password-123!",
               "name": "History invite", "inviteCode": branch["inviteCode"]}
    signed_up = client.post("/nadreego/admin/signup", json=payload)
    assert signed_up.status_code == 201, signed_up.text
    rows = histories(setup, signed_up.json()["adminId"])
    assert len(rows) == 1
    row = rows[0]
    assert row["spot_master_id"] == branch["spot_id"] and row["access_type"] == "manage"
    assert row["assigned_by"] == "primary" and row["released_at"] is None
    scope = setup["db"].table("MSP_ADMIN_SPOT_SCOPE")
    with setup["engine"].connect() as connection:
        assigned_at = connection.scalar(select(scope.c.granted_at).where(scope.c.admin_id == row["admin_id"]))
    assert row["assigned_at"] == assigned_at
    assert client.post("/nadreego/admin/signup", json=payload).status_code != 201
    assert histories(setup, row["admin_id"]) == rows


def test_pending_signup_waits_for_approval_and_role_transfer_does_not_duplicate_history(client, setup, signin):
    signed_up = client.post("/nadreego/admin/signup", json={
        "loginId": "history-pending", "email": "history-pending@example.com", "password": "Test-password-123!",
        "name": "History pending", "representativeEmail": "primary@example.com"})
    assert signed_up.status_code == 201, signed_up.text
    ident = signed_up.json()["adminId"]
    assert histories(setup, ident) == []
    headers = signin()
    action = {"email": "history-pending@example.com", "action": "APPROVE"}
    assert client.post("/nadreego/shop/adminRequestAction", headers=headers, json=action).status_code == 200
    rows = histories(setup, ident)
    assert len(rows) == 1 and rows[0]["assigned_by"] == "primary"
    assert client.post("/nadreego/shop/adminRequestAction", headers=headers, json=action).status_code == 409
    assert histories(setup, ident) == rows
    transferred = client.post("/nadreego/admin/roleChange", headers=headers, json={"adminId": ident})
    assert transferred.status_code == 200, transferred.text
    assert histories(setup, ident) == rows


def test_rejected_request_creates_no_assignment(client, setup, signin, applicant):
    email = applicant("history-rejected")
    response = client.post("/nadreego/shop/adminRequestAction", headers=signin(), json={"email": email, "action": "REJECT"})
    assert response.status_code == 200
    assert histories(setup, "history-rejected") == []


@pytest.mark.parametrize("path", ["remove", "withdraw"])
def test_rental_role_removal_does_not_close_preserved_shared_membership(client, setup, signin, path):
    from test_nadri_flow import prepare_rental_schema
    prepare_rental_schema(setup)
    with Session(setup["engine"]) as session, session.begin():
        record_assignment(setup["db"], session, "general", "root", assigned_at=datetime(2026, 1, 1))
    before = histories(setup, "general")
    if path == "remove":
        response = client.post("/nadreego/shop/adminDelete", headers=signin(), json={"adminId": "general"})
    else:
        response = client.delete("/nadreego/admin/account", headers=signin("general"))
    assert response.status_code == 200, response.text
    assert histories(setup, "general") == before


@pytest.mark.parametrize("other_service", [None, "role", "session"])
def test_privacy_cleanup_ends_history_only_when_shared_membership_is_removed(setup, other_service):
    from app.account_deletion_data import cleanup_sql
    from app.rental_schema import metadata
    metadata.create_all(setup["engine"])
    db = setup["db"]
    with Session(setup["engine"]) as session, session.begin():
        record_assignment(db, session, "general", "root", assigned_at=datetime(2026, 1, 1))
        record_assignment(db, session, "general2", "root", assigned_at=datetime(2026, 1, 1))
        if other_service == "role":
            session.execute(db.table("MSP_ADMIN_ROLE").insert().values(admin_id="general", role_code="viewer"))
        if other_service == "session":
            session.execute(db.table("MSP_REFRESH_TOKEN").insert().values(token_id="shared-service", admin_id="general",
                token_hash="isolated-shared-token", user_agent="other-service", issued_at=now(), expires_at=now() + timedelta(days=1)))
    original = histories(setup, "general")[0]
    with Session(setup["engine"]) as session, session.begin():
        retained, _ = cleanup_sql(db, session, {"admins": [{"id": "general"}], "scope": "SELF", "spots": []}, [])
    row = histories(setup, "general")[0]
    admins, scope = db.table("MSP_ADMIN"), db.table("MSP_ADMIN_SPOT_SCOPE")
    with setup["engine"].connect() as connection:
        account = connection.execute(select(admins).where(admins.c.admin_id == "general")).mappings().one()
        relation = connection.execute(select(scope).where(scope.c.admin_id == "general")).first()
    if other_service:
        assert row == original and retained
        assert account["primary_spot_master_id"] == "root" and relation is not None
    else:
        assert not retained and row["released_at"] is not None
        assert row["assigned_at"] == original["assigned_at"] and row["assigned_by"] == original["assigned_by"]
        assert account["primary_spot_master_id"] is None and relation is None
    assert histories(setup, "general2")[0]["released_at"] is None
