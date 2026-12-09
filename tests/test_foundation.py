from datetime import datetime, timezone

import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError
from redis import RedisError

from app.config import Settings
from app.errors import Problem
from app.main import create_app
from app.security import RateLimiter, business_today


def test_unconfigured_app_starts_but_cannot_access_database():
    app = create_app(Settings(_env_file=None))
    with TestClient(app) as client:
        assert client.get("/health/live").status_code == 200
        assert client.get("/health/ready").status_code == 503
        response = client.post("/nadreego/admin/login", json={"email": "x", "password": "private"})
        assert response.status_code == 503 and "private" not in response.text
        assert response.headers["Cache-Control"] == "no-store"


def test_frontend_origin_allows_customer_request_headers():
    origin = "https://www.riderlog-lte.com:50045"
    app = create_app(Settings(_env_file=None, cors_origins=origin))
    with TestClient(app) as client:
        response = client.options("/api/v1/nadree/rental/request", headers={"Origin": origin,
            "Access-Control-Request-Method": "POST",
            "Access-Control-Request-Headers": "authorization,content-type"})
        assert response.status_code == 200
        assert response.headers["access-control-allow-origin"] == origin
        assert "authorization" in response.headers["access-control-allow-headers"].lower()


def test_production_has_no_secret_fallback():
    with pytest.raises(RuntimeError):
        create_app(Settings(_env_file=None, env="production"))
    with pytest.raises(ValidationError):
        Settings(_env_file=None, access_minutes=0)


def test_business_date_uses_bali_midnight(monkeypatch):
    class Clock:
        @classmethod
        def now(cls, tz):
            return datetime(2026, 9, 14, 16, 0, tzinfo=timezone.utc)

    monkeypatch.setattr("app.security.datetime", Clock)
    assert business_today(Settings(_env_file=None)).isoformat() == "2026-09-15"


def test_limiter_fails_closed_and_uses_hashed_keys():
    limiter = RateLimiter("")
    with pytest.raises(Problem) as error:
        limiter.check("secret-email")
    assert error.value.code == "RATE_LIMIT_NOT_CONFIGURED"

    class RedisClient:
        def eval(self, script, count, key, seconds):
            assert "secret-email" not in key
            return 11

    limiter.redis = RedisClient()
    with pytest.raises(Problem) as error:
        limiter.check("secret-email")
    assert error.value.code == "RATE_LIMITED"

    class FailedRedis:
        def eval(self, *args):
            raise RedisError("private connection details")

    limiter.redis = FailedRedis()
    with pytest.raises(Problem) as error:
        limiter.check("secret-email")
    assert error.value.code == "RATE_LIMIT_UNAVAILABLE"


def test_openapi_has_exact_work_group_routes(client):
    docs = client.get("/docs")
    redoc = client.get("/redoc")
    assert docs.status_code == 200 and "swagger-ui" in docs.text
    assert redoc.status_code == 200 and "redoc" in redoc.text.lower()
    openapi = client.get("/openapi.json").json()
    paths = openapi["paths"]
    assert "/api/v1/nadree/rental/requests/{request_id}" not in paths
    parameters = paths["/api/v1/nadree/rental/request"]["post"].get("parameters", [])
    assert not any(p["name"] == "Idempotency-Key" for p in parameters)
    assert len([path for path in paths if not path.startswith("/health/")]) == 108
    assert {path for path in paths if path.startswith("/rental-stats/")} == {
        "/rental-stats/api/login", "/rental-stats/api/logout",
        "/rental-stats/api/session", "/rental-stats/api/summary"}
    assert "/rental-stats" not in paths  # The browser HTML shell is not a JSON operation.
    assert "/branch-fleet" not in paths
    assert "get" in paths["/nadreego/organizations/fleet"]
    assert paths["/nadreego/organizations/fleet"]["get"]["security"]
    for path in ("/rental-stats/api/session", "/rental-stats/api/summary"):
        assert paths[path]["get"]["security"] == [{"StatisticsSession": []}]
    assert "post" in paths["/api/v1/nadree/rental/reservations/{reservation_id}/receive"]
    assert "post" in paths["/api/v1/nadree/rental/onsite/requests"]
    payment_return = paths["/api/v1/nadree/rental/payment/return"]["get"]
    assert "text/html" in payment_return["responses"]["200"]["content"]
    assert not payment_return.get("security")
    assert {"get", "put"}.issubset(paths["/nadreego/shop/paypal-merchant"])
    assert "/nadreego/sensor/qr/resolve" not in paths
    qr_request = paths["/nadreego/vehicle/qr/validate"]["post"]["requestBody"]["content"]["application/json"]
    assert qr_request["example"] == {"qrCode": "NDR-Ab12Cd34"}
    qr_link = paths["/nadreego/vehicle/qr/link"]["post"]
    assert qr_link["security"]
    assert qr_link["requestBody"]["content"]["application/json"]["example"] == {
        "vehicleNumber": "DK-TEST-301", "qrToken": "NDR-Ab12Cd34"}
    assert "post" in paths["/nadreego/booking/location-correction"]
    assert "get" in paths["/nadreego/booking/{booked_no}/location-corrections"]
    correction = paths["/nadreego/booking/location-correction"]["post"]["requestBody"]["content"]["application/json"]
    assert correction["example"]["changeType"] == "CORRECTION"
    assert "/nadreego/admin/signup" in paths
    assert "/api/v1/nadree/rental/request/cancel" in paths
    for path in ("/api/v1/nadree/user/login", "/api/v1/nadree/user/profile", "/api/v1/nadree/user/account", "/api/v1/nadree/rental/availability",
                 "/api/v1/nadree/rental/request", "/api/v1/nadree/rental/payment/order",
                 "/api/v1/nadree/rental/payment/capture", "/api/v1/nadree/rental/payment/{paymentId}",
                 "/api/v1/nadree/rental/ongoing",
                 "/api/v1/nadree/rental/completed", "/api/v1/nadree/user/refresh", "/api/v1/nadree/user/logout"):
        assert path in paths
    assert "/nadreego/admin/refresh" in paths
    assert "get" in paths["/nadreego/admin/refresh"]
    assert "post" in paths["/nadreego/admin/fcmToken"]
    assert "/nadreego/rent/passport" not in paths
    assert "/nadreego/rent/passport/{booked_no}" not in paths
    assert openapi["info"]["description"].find("NRTEST-WEB-MODEL-125") >= 0
    assert openapi["components"]["schemas"]["CustomerModel"]["example"]["modelId"] == "NRTEST-WEB-MODEL-125"
    assert openapi["components"]["schemas"]["CustomerPrice"]["example"]["totalOptions"] == [105, 165]
    assert openapi["components"]["schemas"]["RentApprove"]["example"]["handoverId"]
    assert openapi["components"]["schemas"]["CustomerQrLookup"]["example"]["reservationStatus"] == "HANDOVER_PENDING"
    assert paths["/nadreego/rent/approve"]["post"]["responses"]["200"]["content"]["application/json"]["example"]["currentState"] == "ON_RENT"
    outcomes = paths["/api/v1/nadree/rental/onsite/requests/{client_request_id}"]["get"]["responses"]
    assert outcomes["404"]["content"]["application/json"]["examples"]["notFoundIsNotFinal"]["value"]["requestStatus"] == "UNKNOWN"
    assert outcomes["202"]["content"]["application/json"]["examples"]["processing"]["value"]["requestFinal"] is False
    assert outcomes["200"]["content"]["application/json"]["examples"]["rejected"]["value"]["canStartNewRequest"] is True
    assert "post" in paths["/api/v1/nadree/rental/onsite/requests/{client_request_id}/close"]
    blocked = paths["/api/v1/nadree/rental/reservations/{reservation_id}/receive"]["post"]["responses"]["409"]
    assert blocked["content"]["application/json"]["examples"]["RECEIPT_DEADLINE_EXPIRED"]["value"]["errorCode"] == "RECEIPT_DEADLINE_EXPIRED"
    delivery_example = paths["/nadreego/shop/delivery/regions"]["get"]["responses"]["200"]
    assert delivery_example["content"]["application/json"]["example"]["items"][1]["regionCode"] == "NRTEST-CANGGU"


def test_configured_cors_allows_web_origin():
    origin = "https://www.riderlog-lte.com:50045"
    app = create_app(Settings(_env_file=None, cors_origins=origin))
    with TestClient(app) as configured_client:
        headers = {"Origin": origin}
        response = configured_client.get("/health/live", headers=headers)
        assert response.status_code == 200
        assert response.headers["access-control-allow-origin"] == origin

        preflight = configured_client.options(
            "/api/v1/nadree/rental/request",
            headers={
                "Origin": origin,
                "Access-Control-Request-Method": "POST",
                "Access-Control-Request-Headers": "authorization,content-type",
            },
        )
        assert preflight.status_code == 200
        assert preflight.headers["access-control-allow-origin"] == origin
        assert "authorization" in preflight.headers["access-control-allow-headers"].lower()
