"""Тесты JSON-логирования, маскирования секретов/ПДн и проброса request_id для Payments."""

import json
import logging
from unittest.mock import MagicMock

from fastapi.testclient import TestClient

from app.logging_config import (
    JsonLogFormatter,
    clear_request_id,
    configure_logging,
    get_request_id,
    request_id_context,
)
from app.main import app
from app.publisher import RabbitMQEventPublisher


def test_json_formatter_and_redaction() -> None:
    fmt = JsonLogFormatter(service="payments", component="api")
    rec = logging.LogRecord(
        name="payments.test",
        level=logging.INFO,
        pathname=__file__,
        lineno=1,
        msg=(
            "Stripe-Signature: t=1,v1=sigsecret "
            "sk_live_SecretKey99999 whsec_SecretHook99999 "
            "email=payer@example.com card 4242-4242-4242-4242"
        ),
        args=(),
        exc_info=None,
    )
    with request_id_context("req-payments-01"):
        line = fmt.format(rec)
    assert "\n" not in line
    data = json.loads(line)
    assert data["timestamp"].endswith("Z")
    assert data["service"] == "payments"
    assert data["component"] == "api"
    assert data["request_id"] == "req-payments-01"
    for secret in (
        "sigsecret",
        "sk_live_SecretKey99999",
        "whsec_SecretHook99999",
        "payer@example.com",
        "4242-4242-4242-4242",
    ):
        assert secret not in data["message"]
    assert "p***@example.com" in data["message"]


def test_middleware_health_suppression_and_query_exclusion(caplog: object) -> None:
    configure_logging("payments", "api", level="INFO")
    clear_request_id()
    client = TestClient(app)
    with caplog.at_level(logging.INFO):  # type: ignore[attr-defined]
        assert client.get("/health/live").status_code == 200
        assert not [
            r
            for r in caplog.records  # type: ignore[attr-defined]
            if r.name == "payments.http"
        ]
        r = client.get(
            "/not-found?token=secret-q",
            headers={"X-Request-ID": "req-pay-http-1"},
        )
        assert r.status_code == 404
        assert r.headers["X-Request-ID"] == "req-pay-http-1"
    assert get_request_id() is None
    rec = next(
        r
        for r in caplog.records  # type: ignore[attr-defined]
        if r.name == "payments.http"
    )
    assert rec.path == "/not-found"
    assert rec.request_id == "req-pay-http-1"


def test_payments_publisher_sets_amqp_header_without_changing_body() -> None:
    pub = RabbitMQEventPublisher(
        host="localhost",
        port=5672,
        user="u",
        password="p",
    )
    mock_channel = MagicMock()
    pub._ensure_channel = MagicMock(return_value=mock_channel)  # type: ignore[method-assign]
    pub._topology_declared = True

    envelope = {
        "event_id": "evt-pay-1",
        "event_type": "payment.succeeded",
        "event_version": 1,
        "data": {"order_id": 55},
    }
    with request_id_context("req-pay-amqp-1"):
        pub.publish_event(routing_key="payment.succeeded", envelope=envelope)

    call_kwargs = mock_channel.basic_publish.call_args.kwargs
    assert json.loads(call_kwargs["body"].decode("utf-8")) == envelope
    assert call_kwargs["properties"].headers == {"x-request-id": "req-pay-amqp-1"}
    assert get_request_id() is None
