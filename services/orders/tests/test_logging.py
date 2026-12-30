"""Тесты JSON-логирования, маскирования секретов/ПДн и проброса request_id для Orders."""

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
    request_id_context,
)
from app.main import app
from app.modules.accounts.users_client import UsersClient
from app.modules.cart.client import CartClient
from app.modules.catalog.client import CatalogClient
from app.modules.orders.payment_consumer import RabbitMQPaymentEventConsumer
from app.modules.orders.payments_client import HttpPaymentsClient
from app.modules.orders.publisher import RabbitMQEventPublisher


def test_json_formatter_and_redaction() -> None:
    fmt = JsonLogFormatter(service="orders", component="api")
    rec = logging.LogRecord(
        name="orders.test",
        level=logging.ERROR,
        pathname=__file__,
        lineno=1,
        msg=(
            "email=orderbuyer@example.com phone=+359888999000 "
            "password=OrdersSecretPass! Authorization: Bearer super.jwt.tok "
            "card=4242424242424242"
        ),
        args=(),
        exc_info=None,
    )
    with request_id_context("req-orders-001"):
        line = fmt.format(rec)
    assert "\n" not in line
    data = json.loads(line)
    assert data["timestamp"].endswith("Z")
    assert data["service"] == "orders"
    assert data["component"] == "api"
    assert data["request_id"] == "req-orders-001"
    for secret in (
        "orderbuyer@example.com",
        "+359888999000",
        "OrdersSecretPass!",
        "super.jwt.tok",
        "4242424242424242",
    ):
        assert secret not in data["message"]
    assert "o***@example.com" in data["message"]


def test_middleware_health_suppression_and_query_exclusion(caplog: object) -> None:
    configure_logging("orders", "api", level="INFO")
    clear_request_id()
    client = TestClient(app)
    with caplog.at_level(logging.INFO):  # type: ignore[attr-defined]
        assert client.get("/health/live").status_code == 200
        assert not [
            r
            for r in caplog.records  # type: ignore[attr-defined]
            if r.name == "orders.http"
        ]
        r = client.get(
            "/not-found?secret=xyz",
            headers={"X-Request-ID": "req-orders-http-1"},
        )
        assert r.status_code == 404
        assert r.headers["X-Request-ID"] == "req-orders-http-1"
    assert get_request_id() is None
    rec = next(
        r
        for r in caplog.records  # type: ignore[attr-defined]
        if r.name == "orders.http"
    )
    assert rec.path == "/not-found"
    assert rec.request_id == "req-orders-http-1"


def test_orders_internal_clients_propagate_request_id() -> None:
    seen: dict[str, list[str | None]] = {
        "users": [],
        "catalog": [],
        "cart": [],
        "payments": [],
    }

    uc = UsersClient(
        base_url="http://users.local",
        internal_token="tok-u",
        transport=httpx.MockTransport(
            lambda r: (
                seen["users"].append(r.headers.get("X-Request-ID")),
                httpx.Response(404),
            )[1]
        ),
    )
    cat = CatalogClient(
        base_url="http://catalog.local",
        internal_token="tok-c",
        transport=httpx.MockTransport(
            lambda r: (
                seen["catalog"].append(r.headers.get("X-Request-ID")),
                httpx.Response(200, json=[]),
            )[1]
        ),
    )
    cart = CartClient(
        base_url="http://cart.local",
        internal_token="tok-k",
        transport=httpx.MockTransport(
            lambda r: (
                seen["cart"].append(r.headers.get("X-Request-ID")),
                httpx.Response(200, json={"cleared": True}),
            )[1]
        ),
    )
    pay = HttpPaymentsClient(
        base_url="http://payments.local",
        internal_token="tok-p",
    )
    assert "X-Request-ID" not in pay._headers()
    try:
        with request_id_context("req-orders-chain-1"):
            uc.get_user_status(1)
            cat.get_products_batch([1])
            cart.clear_purchased(user_id=1, order_id=10)
            assert pay._headers()["X-Request-ID"] == "req-orders-chain-1"
    finally:
        cart.close()

    assert seen["users"] == ["req-orders-chain-1"]
    assert seen["catalog"] == ["req-orders-chain-1"]
    assert seen["cart"] == ["req-orders-chain-1"]
    assert get_request_id() is None


def test_orders_publisher_sets_amqp_header_without_changing_body() -> None:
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
        "event_id": "evt-ord-1",
        "event_type": "order.paid",
        "event_version": 1,
        "data": {"order_id": 12},
    }
    with request_id_context("req-ord-amqp-1"):
        pub.publish_event(routing_key="order.paid", envelope=envelope)

    call_kwargs = mock_channel.basic_publish.call_args.kwargs
    assert json.loads(call_kwargs["body"].decode("utf-8")) == envelope
    assert call_kwargs["properties"].headers == {"x-request-id": "req-ord-amqp-1"}
    assert get_request_id() is None


def test_payment_consumer_handles_request_id_and_legacy() -> None:
    consumer = RabbitMQPaymentEventConsumer(session_factory=MagicMock())
    ch = MagicMock()
    consumer._handle_message(
        ch,
        SimpleNamespace(delivery_tag=1),
        SimpleNamespace(headers={"x-request-id": "req-pay-to-ord"}),
        b"{bad-json",
    )
    assert get_request_id() is None
    ch.basic_nack.assert_called_once_with(delivery_tag=1, requeue=False)

    ch2 = MagicMock()
    consumer._handle_message(
        ch2,
        SimpleNamespace(delivery_tag=2),
        SimpleNamespace(headers=None),
        b"{bad-json",
    )
    assert get_request_id() is None
    ch2.basic_nack.assert_called_once_with(delivery_tag=2, requeue=False)
