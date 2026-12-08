from datetime import date, datetime, timedelta, timezone

import bcrypt
import jwt
import pytest
from pydantic import SecretStr
from sqlalchemy import event

from app.security import sign_access
from app.spot_statistics import AUDIENCE, COOKIE, session_key
from test_nadri_flow import prepare_rental_schema

BASE = "/rental-stats"
PASSWORD = "isolated-statistics-password"


@pytest.fixture
def statistics(setup):
    tables = prepare_rental_schema(setup)
    setup["settings"].stats_password_hash = SecretStr(bcrypt.hashpw(PASSWORD.encode(), bcrypt.gensalt(rounds=4)).decode())
    spots = setup["db"].table("MSP_SPOT_MASTER")
    with setup["engine"].begin() as conn:
        conn.execute(spots.insert(), [dict(spot_master_id="grandchild", contract_id="CT1", org_id="root",
            unit_code="CT1-ORG01-SP01-SP01", unit_name="Grandchild", is_active=0),
            dict(spot_master_id="other-org", contract_id="CT1", org_id="other-org",
                unit_code="CT1-ORG01-OTHER", unit_name="Other organization", is_active=1),
            dict(spot_master_id="other-contract", contract_id="CT2", org_id="root",
                unit_code="CT1-ORG01-FOREIGN", unit_name="Other contract", is_active=1)])
        for spot, states in [("root", ["REQUESTED", "APPROVED", "CANCELED"]),
                ("child", ["REJECTED", "RETURNED"]), ("grandchild", ["EXPIRED"]),
                ("sibling", ["REQUESTED"]), ("other-org", ["REQUESTED"]),
                ("other-contract", ["REQUESTED"]), ("foreign", ["REQUESTED"])]:
            for i, state in enumerate(states):
                conn.execute(tables["MSP_RESERVATION"].insert().values(reservation_id=spot + str(i),
                    uid_token=None, spot_master_id=spot, model_id="stats-model",
                    start_datetime=datetime(2026, 1, 1), end_datetime=datetime(2026, 1, 2), reservation_status=state))
        for spot, states in [("root", ["ON_RENT", "RETURNED"]), ("child", ["RETURNED", "CANCELED", "OVERDUE"]),
                ("grandchild", ["RETURNED"]), ("sibling", ["RETURNED"]),
                ("other-org", ["RETURNED"]), ("other-contract", ["RETURNED"])]:
            for i, state in enumerate(states):
                conn.execute(tables["MSP_RENTAL_CONTRACT"].insert().values(rental_contract_id=spot + str(i),
                    vehicle_id="stats-vehicle", uid_token=None, pickup_spot_master_id=spot,
                    return_spot_master_id="foreign", planned_end_date=date(2026, 1, 2), contract_status=state))
    return setup


def login(client):
    response = client.post(BASE + "/api/login", json={"username": "admin", "password": PASSWORD})
    assert response.status_code == 200, response.text
    return response


def test_page_is_login_first_without_secrets_or_private_data(client):
    page = client.get(BASE)
    assert page.status_code == 200
    assert 'id="login-screen"' in page.text
    assert 'id="dashboard" class="layout" hidden' in page.text
    assert PASSWORD not in page.text
    assert "NADREE_STATS_PASSWORD_HASH" not in page.text
    assert "__NONCE__" not in page.text
    assert "frame-ancestors 'none'" in page.headers["content-security-policy"]
    assert "'unsafe-inline'" not in page.headers["content-security-policy"]
    assert page.headers["cache-control"] == "no-store"


def test_anonymous_cannot_read_counts_even_when_id_known(statistics):
    client = statistics["client"]
    for route in ["/api/session", "/api/summary?spot_master_id=root"]:
        response = client.get(BASE + route)
        assert response.status_code == 401
        assert response.json()["errorCode"] == "AUTH_REQUIRED"


@pytest.mark.parametrize("username,password", [("admin", "wrong"), ("other", PASSWORD), ("관리자", PASSWORD)])
def test_wrong_login_never_creates_session(statistics, username, password):
    response = statistics["client"].post(BASE + "/api/login", json={"username": username, "password": password})
    assert response.status_code == 401
    assert COOKIE not in statistics["client"].cookies


def test_login_cookie_session_and_logout(statistics):
    client = statistics["client"]
    response = login(client)
    cookie = response.headers["set-cookie"]
    assert "HttpOnly" in cookie and "SameSite=strict" in cookie and "Max-Age=3600" in cookie
    assert "Path=/rental-stats" in cookie
    assert response.json() == {"status": "success"}
    assert client.get(BASE + "/api/session").status_code == 200
    assert client.post(BASE + "/api/logout").status_code == 200
    assert client.get(BASE + "/api/session").status_code == 401
    assert any(key.startswith("statistics-login:ip:") and limit == 5 for key, limit, _ in statistics["limiter"].calls)


def test_expired_forged_and_other_audience_tokens_denied(statistics):
    client, settings = statistics["client"], statistics["settings"]
    at = datetime.now(timezone.utc)
    expired = jwt.encode(dict(sub="admin", aud=AUDIENCE, iss=settings.jwt_issuer,
        iat=at - timedelta(hours=2), exp=at - timedelta(hours=1), jti="isolated"), session_key(settings), algorithm="HS256")
    for token in ["forged", expired, sign_access(settings, "primary", "isolated-session", int(at.timestamp()))]:
        client.cookies.set(COOKIE, token, path=BASE)
        assert client.get(BASE + "/api/summary?spot_master_id=root").status_code == 401


def test_password_rotation_invalidates_statistics_session(statistics):
    client = statistics["client"]
    login(client)
    statistics["settings"].stats_password_hash = SecretStr(bcrypt.hashpw(b"changed-test-password", bcrypt.gensalt(rounds=4)).decode())
    assert client.get(BASE + "/api/session").status_code == 401


def test_unconfigured_login_fails_closed(setup):
    response = setup["client"].post(BASE + "/api/login", json={"username": "admin", "password": PASSWORD})
    assert response.status_code == 503
    assert response.json()["errorCode"] == "STATISTICS_NOT_CONFIGURED"


def test_root_includes_deep_inactive_children_without_row_multiplication(statistics):
    client = statistics["client"]
    login(client)
    statements = []
    def record(connection, cursor, statement, parameters, context, many):
        statements.append(statement)
    event.listen(statistics["engine"], "before_cursor_execute", record)
    try:
        response = client.get(BASE + "/api/summary?spot_master_id=root")
    finally:
        event.remove(statistics["engine"], "before_cursor_execute", record)
    assert response.status_code == 200, response.text
    data = response.json()
    assert (data["totalRentals"], data["totalReservations"], data["completedRentals"]) == (6, 6, 3)
    assert data["spotCount"] == 3
    assert {item["spotMasterId"] for item in data["items"]} == {"root", "child", "grandchild"}
    assert next(i for i in data["items"] if i["spotMasterId"] == "grandchild")["isActive"] is False
    assert len(statements) == 4
    assert all(sql.lstrip().upper().startswith("SELECT") for sql in statements)
    assert not any(key in response.text for key in ("passportNumber", "uidToken", "password", "customerName"))


def test_child_query_excludes_ancestors_and_zero_branch_is_success(statistics):
    client = statistics["client"]
    login(client)
    data = client.get(BASE + "/api/summary?spot_master_id=child").json()
    assert (data["totalRentals"], data["totalReservations"], data["completedRentals"]) == (4, 3, 2)
    assert data["spotCount"] == 2
    spots = statistics["db"].table("MSP_SPOT_MASTER")
    with statistics["engine"].begin() as c:
        c.execute(spots.insert().values(spot_master_id="empty", contract_id="CT1", org_id="root", unit_code="CT1-ORG01-EMPTY", unit_name="Empty"))
    empty = client.get(BASE + "/api/summary?spot_master_id=empty")
    assert empty.status_code == 200
    assert [empty.json()[key] for key in ("totalRentals", "totalReservations", "completedRentals")] == [0, 0, 0]


def test_missing_and_invalid_spot_ids(statistics):
    client = statistics["client"]
    login(client)
    assert client.get(BASE + "/api/summary?spot_master_id=does-not-exist").status_code == 404
    assert client.get(BASE + "/api/summary?spot_master_id=").status_code == 422
    assert client.get(BASE + "/api/summary?spot_master_id=" + "x" * 37).status_code == 422


def test_secure_cookie_and_login_rate_limit(statistics, monkeypatch):
    from app.errors import Problem
    response = statistics["client"].post("https://testserver" + BASE + "/api/login",
        json={"username": "admin", "password": PASSWORD})
    assert response.status_code == 200
    assert "Secure" in response.headers["set-cookie"]
    def limited(*args, **kwargs):
        raise Problem(429, "RATE_LIMITED", retry_after=60)
    monkeypatch.setattr(statistics["limiter"], "check", limited)
    response = statistics["client"].post(BASE + "/api/login", json={"username": "admin", "password": PASSWORD})
    assert response.status_code == 429


def test_password_setup_preserves_existing_env_and_permissions(tmp_path, monkeypatch, capsys):
    from app.statistics_password import main
    monkeypatch.chdir(tmp_path)
    path = tmp_path / ".env"
    path.write_text("EXISTING_VALUE='preserve me'\n")
    path.chmod(0o600)
    monkeypatch.setattr("app.statistics_password.getpass.getpass", lambda prompt: PASSWORD)
    main()
    from dotenv import dotenv_values
    values = dotenv_values(path)
    assert values["EXISTING_VALUE"] == "preserve me"
    assert bcrypt.checkpw(PASSWORD.encode(), values["NADREE_STATS_PASSWORD_HASH"].encode())
    assert path.stat().st_mode & 0o777 == 0o600
    assert PASSWORD not in capsys.readouterr().out
    before = path.read_bytes()
    with pytest.raises(SystemExit):
        main()
    assert path.read_bytes() == before
