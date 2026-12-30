"""Тесты JSON-логирования, маскирования ПДн/секретов и восстановления request_id для Notifications."""

import json
import logging
from types import SimpleNamespace
from unittest.mock import MagicMock

from app.consumer import RabbitMQEventConsumer
from app.logging_config import (
    JsonLogFormatter,
    get_request_id,
    request_id_context,
)
from app.repository import ClaimedDelivery
from app.worker import DeliveryWorker


def test_json_formatter_masks_email_phone_and_tokens() -> None:
    fmt = JsonLogFormatter(service="notifications", component="worker")
    rec = logging.LogRecord(
        name="notifications.test",
        level=logging.INFO,
        pathname=__file__,
        lineno=1,
        msg="email=notify@example.com phone=+359888333444 auth_token=twilio-secret-99",
        args=(),
        exc_info=None,
    )
    with request_id_context("req-notif-001"):
        line = fmt.format(rec)
    assert "\n" not in line
    data = json.loads(line)
    assert data["timestamp"].endswith("Z")
    assert data["service"] == "notifications"
    assert data["component"] == "worker"
    assert data["request_id"] == "req-notif-001"
    assert "notify@example.com" not in data["message"]
    assert "n***@example.com" in data["message"]
    assert "+359888333444" not in data["message"]
    assert "twilio-secret-99" not in data["message"]


def test_consumer_restores_and_clears_request_id_and_handles_legacy() -> None:
    consumer = RabbitMQEventConsumer(session_factory=MagicMock())
    ch = MagicMock()
    consumer._handle_message(
        ch,
        SimpleNamespace(delivery_tag=1, redelivered=False),
        SimpleNamespace(headers={"x-request-id": "req-ord-to-notif"}),
        b"{bad-json",
    )
    assert get_request_id() is None
    ch.basic_nack.assert_called_once_with(delivery_tag=1, requeue=False)

    ch2 = MagicMock()
    consumer._handle_message(
        ch2,
        SimpleNamespace(delivery_tag=2, redelivered=False),
        SimpleNamespace(headers=None),
        b"{bad-json",
    )
    assert get_request_id() is None
    ch2.basic_nack.assert_called_once_with(delivery_tag=2, requeue=False)


def test_delivery_worker_restores_and_clears_request_id() -> None:
    seen_request_ids: list[str | None] = []

    class FakeEmailSender:
        timeout = 5.0

        def send_email(self, **_kwargs: object) -> str:
            seen_request_ids.append(get_request_id())
            return "msg-1"

    session = MagicMock()
    session_cm = MagicMock()
    session_cm.__enter__.return_value = session
    session_cm.__exit__.return_value = None

    worker = DeliveryWorker(
        session_factory=lambda: session_cm,
        email_sender=FakeEmailSender(),  # type: ignore[arg-type]
        sms_sender=MagicMock(timeout=5.0),
    )
    task = ClaimedDelivery(
        delivery_id=1,
        event_id="evt-1",
        channel="email",
        attempt_count=1,
        max_attempts=3,
        processing_token="tok-1",
        reclaimed=False,
        event_type="order.paid",
        order_id=10,
        shipment_id=None,
        payload={
            "order_id": 10,
            "customer_email": "buyer@example.com",
            "total_minor": 1000,
            "currency": "EUR",
        },
        request_id="req-worker-trace-1",
    )
    worker._deliver_email = lambda _t: (  # type: ignore[method-assign]
        seen_request_ids.append(get_request_id()) or "prov-1"
    )
    with request_id_context(task.request_id):
        outcome = worker._deliver_claimed_task(task)
    assert outcome in ("sent", "stale")
    assert seen_request_ids == ["req-worker-trace-1"]
    assert get_request_id() is None
