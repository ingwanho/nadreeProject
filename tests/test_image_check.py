import httpx
import json
import logging
from types import SimpleNamespace
import pytest

from app.image_check import probe
from app import image_check
from test_availability_optimization import inventory
from test_images import image_urls


@pytest.mark.parametrize("status,body,mime,code", [
    (200, b"\xff\xd8test-image", "image/jpeg", None),
    (403, b"<Error><Code>AccessDenied</Code><Message>private-value</Message></Error>", "application/xml", "AccessDenied"),
    (403, b"<Error><Code>ExpiredToken</Code></Error>", "application/xml", "ExpiredToken"),
    (404, b"<Error><Code>NoSuchKey</Code></Error>", "application/xml", "NoSuchKey"),
    (200, b"unexpected", "text/html", "EMPTY_OR_NON_IMAGE_RESPONSE"),
    (200, b"", "image/png", "EMPTY_OR_NON_IMAGE_RESPONSE"),
    (403, b"invalid-xml", "text/plain", "UNREADABLE_ERROR"),
])
def test_probe_classifies_mock_responses_without_exposing_urls(image_urls, status, body, mime, code, caplog):
    def handle(request):
        assert request.method == "GET"
        assert request.url.path == "/models/test.jpg"
        assert "X-Amz-Signature" in request.url.params
        return httpx.Response(status, content=body, headers={"Content-Type": mime})
    with httpx.Client(transport=httpx.MockTransport(handle)) as client:
        result = probe("models/test.jpg", image_urls, client)
    assert result["httpStatus"] == status
    assert result["passed"] is (code is None)
    assert result.get("errorCode") == code
    assert not any(secret in str(result) + caplog.text for secret in (
        "private-value", "X-Amz-Signature", "test-secret-not-real", "test-session-not-real"))


def test_probe_does_not_fetch_arbitrary_external_hosts(image_urls):
    def no_fetch(request):
        pytest.fail("Do not turn arbitrary DB URLs into server-side requests")
    with httpx.Client(transport=httpx.MockTransport(no_fetch)) as client:
        assert probe("https://example.com/image.jpg", image_urls, client)["errorCode"] == "NOT_A_MODEL_S3_KEY"


def test_probe_reports_network_failure_without_exception_url(image_urls):
    def timeout(request):
        raise httpx.ReadTimeout("synthetic private URL", request=request)
    with httpx.Client(transport=httpx.MockTransport(timeout)) as client:
        result = probe("models/test.jpg", image_urls, client)
    assert result["errorCode"] == "IMAGE_NETWORK_ERROR"
    assert "private URL" not in str(result)


@pytest.mark.parametrize("status", [200, 403])
def test_command_reads_db_and_probes_without_logging_signed_url(inventory, image_urls, monkeypatch, capsys, caplog, status):
    ctx = inventory
    ctx["settings"].s3_image_bucket = "nadree-vehicle-img"
    ctx["settings"].s3_image_region = "ap-northeast-2"
    models = ctx["tables"]["MSP_VEHICLE_MODEL"]
    with ctx["engine"].begin() as connection:
        connection.execute(models.update().where(models.c.model_id == "m125").values(model_image_key="models/test.jpg"))
    monkeypatch.setattr(image_check, "Settings", lambda: ctx["settings"])
    monkeypatch.setattr(image_check, "Database", lambda uri: ctx["db"])
    monkeypatch.setattr(image_check.boto3.session, "Session", lambda: SimpleNamespace(client=lambda *args, **kwargs: image_urls._client))
    original_client = httpx.Client
    def handler(request):
        return httpx.Response(status, content=b"image" if status == 200 else b"<Error><Code>AccessDenied</Code><Message>private-value</Message></Error>",
            headers={"Content-Type": "image/jpeg" if status == 200 else "application/xml"})
    monkeypatch.setattr(image_check.httpx, "Client", lambda **kwargs: original_client(transport=httpx.MockTransport(handler), **kwargs))
    monkeypatch.setattr("sys.argv", ["image-check", "--limit", "2"])
    previous = logging.root.manager.disable
    with caplog.at_level(logging.DEBUG):
        assert image_check.main() == (0 if status == 200 else 1)
    output = capsys.readouterr().out
    result = json.loads(output)
    assert result["passed"] is (status == 200)
    assert result["checks"][0]["httpStatus"] == status
    assert logging.root.manager.disable == previous
    assert not any(secret in output + caplog.text for secret in (
        "X-Amz-Signature", "test-secret-not-real", "test-session-not-real", "private-value"))
