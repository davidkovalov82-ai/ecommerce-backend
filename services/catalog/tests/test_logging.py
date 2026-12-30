"""Тесты JSON-логирования, маскирования секретов/ПДн и проброса request_id для Catalog."""

import json
import logging
from types import SimpleNamespace
from unittest.mock import MagicMock

import httpx
from fastapi.testclient import TestClient

from app.logging_config import (
    JsonLogFormatter,
    clear_request_id,
    configure_logging,
    get_request_id,
    redact_sensitive_text,
    request_id_context,
)
from app.main import app
from app.user_consumer import RabbitMQUserEventConsumer
from app.users_client import UsersClient


def test_json_formatter_and_redaction() -> None:
    fmt = JsonLogFormatter(service="catalog", component="api")
    rec = logging.LogRecord(
        name="catalog.test",
        level=logging.WARNING,
        pathname=__file__,
        lineno=1,
        msg="email=seller@example.com phone=+359888222333 password=SecretCatalogPass!",
        args=(),
        exc_info=None,
    )
    with request_id_context("req-catalog-001"):
        line = fmt.format(rec)
    assert "\n" not in line
    data = json.loads(line)
    assert data["timestamp"].endswith("Z")
    assert data["service"] == "catalog"
    assert data["component"] == "api"
    assert data["request_id"] == "req-catalog-001"
    assert "SecretCatalogPass!" not in data["message"]
    assert "seller@example.com" not in data["message"]
    assert "s***@example.com" in data["message"]
    assert "+359888222333" not in data["message"]
    assert "whsec_abcdef123456" not in redact_sensitive_text("whsec_abcdef123456")


def test_middleware_health_suppression_and_query_exclusion(caplog: object) -> None:
    configure_logging("catalog", "api", level="INFO")
    clear_request_id()
    client = TestClient(app)
    with caplog.at_level(logging.INFO):  # type: ignore[attr-defined]
        assert client.get("/health/live").status_code == 200
        assert not [
            r
            for r in caplog.records  # type: ignore[attr-defined]
            if r.name == "catalog.http"
        ]
        r = client.get(
            "/not-found?secret=abc",
            headers={"X-Request-ID": "req-cat-http-42"},
        )
        assert r.status_code == 404
        assert r.headers["X-Request-ID"] == "req-cat-http-42"
    assert get_request_id() is None
    rec = next(
        r
        for r in caplog.records  # type: ignore[attr-defined]
        if r.name == "catalog.http"
    )
    assert rec.path == "/not-found"
    assert rec.request_id == "req-cat-http-42"


def test_users_client_propagates_request_id() -> None:
    seen: list[str | None] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request.headers.get("X-Request-ID"))
        return httpx.Response(404)

    uc = UsersClient(
        base_url="http://users.local",
        internal_token="tok-1234567890",
        transport=httpx.MockTransport(handler),
    )
    with request_id_context("req-cat-to-users"):
        uc.get_user_status(1)
    assert seen == ["req-cat-to-users"]
    assert get_request_id() is None


def test_user_consumer_restores_and_clears_request_id_and_handles_legacy(
    caplog: object,
) -> None:
    consumer = RabbitMQUserEventConsumer(session_factory=MagicMock())
    channel = MagicMock()
    method = SimpleNamespace(delivery_tag=1)

    with caplog.at_level(logging.WARNING):  # type: ignore[attr-defined]
        consumer._handle_message(
            channel,
            method,
            SimpleNamespace(headers={"x-request-id": "req-from-users-1"}),
            b"{not-json",
        )
    assert get_request_id() is None
    channel.basic_nack.assert_called_once_with(delivery_tag=1, requeue=False)

    # Старое событие без заголовков обрабатывается корректно
    channel2 = MagicMock()
    consumer._handle_message(
        channel2,
        SimpleNamespace(delivery_tag=2),
        SimpleNamespace(headers=None),
        b"{not-json",
    )
    assert get_request_id() is None
    channel2.basic_nack.assert_called_once_with(delivery_tag=2, requeue=False)
