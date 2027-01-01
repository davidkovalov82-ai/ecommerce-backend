"""Тесты 4 новых email-only событий (order.created/cancelled/delivered/refunded)."""

import datetime
import json
import uuid
from unittest.mock import MagicMock

import pytest
from sqlalchemy.orm import Session, sessionmaker

from app.contracts import (
    EMAIL_ONLY_EVENT_TYPES,
    InvalidEventContract,
    parse_and_validate_event,
)
from app.models import NotificationDelivery
from app.repository import NotificationRepository
from app.worker import DeliveryWorker


@pytest.mark.parametrize(
    ("event_type", "data"),
    [
        (
            "order.created",
            {
                "order_id": 101,
                "customer_email": "buyer@example.com",
                "total_minor": 4500,
                "currency": "eur",
                "created_at": "2027-01-01T12:00:00+00:00",
            },
        ),
        (
            "order.cancelled",
            {
                "order_id": 102,
                "customer_email": "buyer@example.com",
                "total_minor": 2500,
                "currency": "EUR",
                "reason": "customer_cancel",
            },
        ),
        (
            "order.delivered",
            {
                "order_id": 103,
                "customer_email": "buyer@example.com",
                "delivered_at": "2027-01-02T12:00:00+00:00",
            },
        ),
        (
            "order.refunded",
            {
                "order_id": 104,
                "customer_email": "buyer@example.com",
                "amount_minor": 4500,
                "currency": "EUR",
                "refund_id": "re_test_123",
            },
        ),
    ],
)
def test_email_only_events_create_email_only_and_never_sms(
    db_session: Session,
    session_factory: sessionmaker[Session],
    event_type: str,
    data: dict,
) -> None:
    assert event_type in EMAIL_ONLY_EVENT_TYPES
    event_id = str(uuid.uuid4())
    envelope = {
        "event_id": event_id,
        "event_type": event_type,
        "event_version": 1,
        "occurred_at": datetime.datetime.now(datetime.UTC).isoformat(),
        "producer": "orders",
        "data": {**data, "customer_phone": "+359888111222"},
    }
    raw = json.dumps(envelope).encode("utf-8")
    validated = parse_and_validate_event(raw)
    assert validated.event_type == event_type
    assert validated.customer_phone is None

    repo = NotificationRepository(db_session)
    res1 = repo.ingest_event(validated, email_max_attempts=3, sms_max_attempts=3)
    res2 = repo.ingest_event(validated, email_max_attempts=3, sms_max_attempts=3)
    db_session.commit()

    assert res1.event_inserted is True
    assert res1.created_channels == ("email",)
    assert res1.skipped_channels.get("sms") == "channel_disabled_for_event_type"
    assert res2.event_inserted is False

    deliveries = (
        db_session.query(NotificationDelivery)
        .filter(NotificationDelivery.event_id == event_id)
        .all()
    )
    assert [d.channel for d in deliveries] == ["email"]

    email_mock = MagicMock()
    email_mock.timeout = 5.0
    sms_mock = MagicMock()
    sms_mock.timeout = 5.0
    worker = DeliveryWorker(
        session_factory=session_factory,
        email_sender=email_mock,
        sms_sender=sms_mock,
    )
    stats = worker.process_once()
    assert stats["sent"] == 1
    assert sms_mock.send_sms.call_count == 0

    expected_method = {
        "order.created": email_mock.send_order_created_email,
        "order.cancelled": email_mock.send_order_cancelled_email,
        "order.delivered": email_mock.send_order_delivered_email,
        "order.refunded": email_mock.send_order_refunded_email,
    }[event_type]
    assert expected_method.call_count == 1


def test_invalid_email_only_event_payload_raises_contract_error() -> None:
    bad = json.dumps(
        {
            "event_id": str(uuid.uuid4()),
            "event_type": "order.refunded",
            "event_version": 1,
            "occurred_at": datetime.datetime.now(datetime.UTC).isoformat(),
            "data": {"order_id": 1, "amount_minor": -10, "currency": "EUR"},
        }
    ).encode("utf-8")
    with pytest.raises(InvalidEventContract):
        parse_and_validate_event(bad)
