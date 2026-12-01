from datetime import datetime, timedelta
from concurrent.futures import ThreadPoolExecutor
from types import SimpleNamespace

import fakeredis
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import event, func, select, text
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import Session

from app.availability_guard import search_guard
from app.availability_read import search_metrics
from app.config import Settings
from app.errors import Problem
from app.security import sign_user_access
from test_availability_optimization import inventory, PATH


def test_ip_rate_limit_returns_retry_after_before_db_access(inventory, monkeypatch):
    ctx = inventory
    ctx["settings"].availability_requests_per_minute = 1
    assert ctx["client"].post(PATH, json=ctx["body"]).status_code == 200
    def no_connection(*args, **kwargs):
        pytest.fail("Denied searches must not open a DB connection")
    monkeypatch.setattr(ctx["engine"], "connect", no_connection)
    result = ctx["client"].post(PATH, json=ctx["body"], headers={"X-Forwarded-For": "192.0.2.200"})
    assert result.status_code == 429
    assert result.json() == {"status": "fail", "errorCode": "RATE_LIMITED"}
    assert 1 <= int(result.headers["Retry-After"]) <= 60
    assert result.headers["Cache-Control"] == "no-store"


def test_per_ip_concurrency_and_release(inventory):
    ctx = inventory
    ctx["settings"].availability_per_ip_concurrency = 1
    held = search_guard(SimpleNamespace(app=ctx["app"], client=SimpleNamespace(host="testclient")))
    next(held)
    try:
        denied = ctx["client"].post(PATH, json=ctx["body"])
        assert denied.status_code == 429 and denied.headers["Retry-After"] == "1"
        other = TestClient(ctx["app"], client=("192.0.2.1", 1234))
        assert other.post(PATH, json=ctx["body"]).status_code == 200
    finally:
        held.close()
    assert ctx["client"].post(PATH, json=ctx["body"]).status_code == 200


def test_global_concurrency_is_shared_across_workers_and_expired_leases_are_reaped(inventory):
    ctx = inventory
    ctx["settings"].availability_total_concurrency = 1
    server = fakeredis.FakeServer()
    ctx["app"].state.limiter.redis = fakeredis.FakeRedis(server=server)
    second = SimpleNamespace(state=SimpleNamespace(settings=ctx["settings"],
        limiter=SimpleNamespace(redis=fakeredis.FakeRedis(server=server))))
    ctx["app"].state.limiter.redis.zadd("nadree:{availability}:active", {"expired-worker": 0})
    held = search_guard(SimpleNamespace(app=ctx["app"], client=SimpleNamespace(host="192.0.2.1")))
    next(held)
    try:
        denied = search_guard(SimpleNamespace(app=second, client=SimpleNamespace(host="192.0.2.2")))
        with pytest.raises(Problem) as caught:
            next(denied)
        assert caught.value.status == 429 and caught.value.retry_after == 1
    finally:
        held.close()
    resumed = search_guard(SimpleNamespace(app=second, client=SimpleNamespace(host="192.0.2.2")))
    next(resumed)
    resumed.close()
    assert second.state.limiter.redis.zcard("nadree:{availability}:active") == 0


def test_simultaneous_admissions_cannot_exceed_shared_limit(inventory):
    ctx = inventory
    ctx["settings"].availability_total_concurrency = 2
    server = fakeredis.FakeServer()
    def attempt(i):
        app = SimpleNamespace(state=SimpleNamespace(settings=ctx["settings"],
            limiter=SimpleNamespace(redis=fakeredis.FakeRedis(server=server))))
        guard = search_guard(SimpleNamespace(app=app, client=SimpleNamespace(host="192.0.2." + str(i))))
        try:
            next(guard)
            return guard
        except Problem as error:
            assert error.status == 429
            return None
    with ThreadPoolExecutor(max_workers=8) as executor:
        guards = list(executor.map(attempt, range(1, 9)))
    accepted = [guard for guard in guards if guard is not None]
    assert len(accepted) == 2
    for guard in accepted:
        guard.close()


def test_ipv4_mapped_address_uses_same_rate_bucket(inventory):
    ctx = inventory
    ctx["settings"].availability_requests_per_minute = 1
    mapped = TestClient(ctx["app"], client=("::ffff:192.0.2.10", 1234))
    plain = TestClient(ctx["app"], client=("192.0.2.10", 1234))
    assert mapped.post(PATH, json=ctx["body"]).status_code == 200
    assert plain.post(PATH, json=ctx["body"]).status_code == 429


@pytest.mark.parametrize("configured", [False, True])
def test_redis_failure_blocks_search_before_db(inventory, monkeypatch, configured):
    ctx = inventory
    server = fakeredis.FakeServer()
    server.connected = False
    ctx["app"].state.limiter.redis = fakeredis.FakeRedis(server=server) if configured else None
    def no_connection(*args, **kwargs):
        pytest.fail("No DB fallback when admission protection is unavailable")
    monkeypatch.setattr(ctx["engine"], "connect", no_connection)
    result = ctx["client"].post(PATH, json=ctx["body"])
    assert result.status_code == 503
    assert result.json()["errorCode"] == ("RATE_LIMIT_UNAVAILABLE" if configured else "RATE_LIMIT_NOT_CONFIGURED")


def test_failed_search_releases_concurrency_slot(inventory, monkeypatch):
    ctx = inventory
    def failed(*args, **kwargs):
        raise Problem(503, "AVAILABILITY_CHECK_TIMEOUT")
    monkeypatch.setattr("app.customer_rentals._availability_for", failed)
    assert ctx["client"].post(PATH, json=ctx["body"]).status_code == 503
    redis = ctx["app"].state.limiter.redis
    assert redis.zcard("nadree:{availability}:active") == 0


@pytest.mark.parametrize("offset", [-1, 0, 1])
def test_search_date_verdict_matches_reservation_without_writes(inventory, offset):
    ctx = inventory
    today = ctx["today"]
    start = today + timedelta(days=offset)
    body = {**ctx["body"], "startDate": str(start), "returnDate": str(start)}
    result = ctx["client"].post(PATH, json=body)
    assert result.status_code == 200, result.text
    assert result.json()["items"]
    for item in result.json()["items"]:
        assert item["canRequest"] == (offset > 0)
        assert item["cannotRequestReason"] == (None if offset > 0 else "RESERVATION_START_PASSED")
    if offset > 0:
        return
    booking = ctx["client"].post("/api/v1/nadree/rental/request", headers={
        "Authorization": "Bearer " + sign_user_access(ctx["settings"], "test-customer")}, json={
        "spotMasterId": "root", "modelId": "m125", "startDate": str(start), "returnDate": str(start),
        "totalPrice": 12, "currency": "USD", "deliveryRequested": False})
    assert booking.status_code == 409 and booking.json()["errorCode"] == "RESERVATION_START_PASSED"
    with ctx["engine"].connect() as connection:
        for name in ("MSP_RESERVATION", "MSP_RENTAL_HANDOVER", "MSP_RENTAL_CONTRACT", "MSP_RENTAL_PAYMENT"):
            assert connection.scalar(select(func.count()).select_from(ctx["db"].table(name))) == 0


@pytest.mark.parametrize("seconds,expected", [(-1, True), (0, False), (1, False)])
def test_bali_midnight_boundary(inventory, monkeypatch, seconds, expected):
    ctx = inventory
    # 16:00 UTC is midnight in Bali (UTC+8).
    day = ctx["start"]
    midnight = datetime.combine(day, datetime.min.time()) - timedelta(hours=8)
    monkeypatch.setattr("app.customer_rentals.now", lambda: midnight + timedelta(seconds=seconds))
    result = ctx["client"].post(PATH, json=ctx["body"])
    assert result.status_code == 200, result.text
    assert all(item["canRequest"] is expected for item in result.json()["items"])


@pytest.mark.parametrize("changes", [dict(minCc=400, maxCc=125), dict(minCc=-1),
    dict(startDate="invalid"), dict(returnDate="invalid")])
def test_invalid_search_conditions_are_rejected(inventory, changes):
    result = inventory["client"].post(PATH, json={**inventory["body"], **changes})
    assert result.status_code == 422 and result.json()["errorCode"] == "INVALID_INPUT"


def test_maximum_inclusive_duration(inventory):
    ctx = inventory
    body = {**ctx["body"], "returnDate": str(ctx["start"] + timedelta(days=29))}
    assert ctx["client"].post(PATH, json=body).status_code == 200
    body["returnDate"] = str(ctx["start"] + timedelta(days=30))
    assert ctx["client"].post(PATH, json=body).status_code == 422


def test_total_time_budget_stops_before_next_query_and_releases_slot(inventory, monkeypatch):
    ctx = inventory
    clock = {"now": 0}
    monkeypatch.setattr("app.availability_read.perf_counter", lambda: clock["now"])
    def slow(request, session, body, **kwargs):
        clock["now"] = 16
        session.execute(text("SELECT 1"))
    monkeypatch.setattr("app.customer_rentals._availability_for", slow)
    result = ctx["client"].post(PATH, json=ctx["body"])
    assert result.status_code == 503 and result.json()["errorCode"] == "AVAILABILITY_CHECK_TIMEOUT"
    assert ctx["app"].state.limiter.redis.zcard("nadree:{availability}:active") == 0


def test_mysql_timeout_is_not_reported_as_empty_inventory(inventory, monkeypatch):
    from pymysql.err import OperationalError as MySQLError
    def timed_out(*args, **kwargs):
        raise OperationalError(None, None, MySQLError(3024, "Synthetic timeout"))
    monkeypatch.setattr("app.customer_rentals._availability_for", timed_out)
    result = inventory["client"].post(PATH, json=inventory["body"])
    assert result.status_code == 503 and result.json()["errorCode"] == "AVAILABILITY_CHECK_TIMEOUT"


def test_mysql_select_hint_is_scoped_to_search_connection(inventory, monkeypatch):
    engine = inventory["engine"]
    # SQLite accepts the comment; this verifies emission/cleanup, not MySQL cancellation.
    monkeypatch.setattr(engine.dialect, "name", "mysql")
    statements = []
    def record(conn, cursor, statement, parameters, context, executemany):
        statements.append(statement)
    event.listen(engine, "after_cursor_execute", record)
    try:
        with Session(engine) as session:
            with search_metrics(session, Settings(_env_file=None)):
                assert session.scalar(text("SELECT 1")) == 1
            assert session.scalar(text("SELECT 1")) == 1
    finally:
        event.remove(engine, "after_cursor_execute", record)
    assert statements == ["SELECT /*+ MAX_EXECUTION_TIME(2000) */ 1", "SELECT 1"]
