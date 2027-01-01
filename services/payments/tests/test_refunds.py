"""Тесты полных возвратов Stripe (outbox, idempotency, ошибки, таймаут, webhook, метрики)."""

import datetime
import json
from typing import Any
from unittest.mock import MagicMock

import stripe
from fastapi.testclient import TestClient
from prometheus_client import generate_latest
from prometheus_client.parser import text_string_to_metric_families
from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

from app.config import settings
from app.main import app
from app.metrics import PAYMENT_REFUND_FAILURE_REASONS, init_refund_metrics
from app.models import (
    PaymentAttempt,
    PaymentDiscrepancy,
    PaymentOutboxEvent,
    PaymentRefund,
    StripeCheckoutSession,
)
from app.repository import PaymentRepository
from app.service import PaymentService

client = TestClient(app)
INTERNAL_HEADERS = {"X-Internal-Token": settings.internal_auth_token}


def _seed_paid_order(
    session: Session,
    *,
    order_id: int,
    amount_minor: int = 5000,
    payment_intent_id: str = "pi_test_seed_1",
) -> tuple[PaymentAttempt, StripeCheckoutSession]:
    attempt = PaymentAttempt(
        order_id=order_id,
        attempt_key=f"order_{order_id}_attempt_1",
        payment_method="stripe_checkout",
        status="succeeded",
        amount_minor=amount_minor,
        currency="EUR",
        mode="test",
    )
    session.add(attempt)
    session.flush()
    sess = StripeCheckoutSession(
        payment_attempt_id=attempt.id,
        order_id=order_id,
        status="completed",
        amount_minor=amount_minor,
        currency="EUR",
        stripe_session_id=f"cs_test_{order_id}",
        stripe_payment_intent_id=payment_intent_id,
        idempotency_key=attempt.attempt_key,
        mode="test",
    )
    session.add(sess)
    session.commit()
    return attempt, sess


def _metric_value(reason: str) -> float:
    body = generate_latest().decode("utf-8")
    for fam in text_string_to_metric_families(body):
        for sample in fam.samples:
            if (
                sample.name == "payment_refund_failures_total"
                and sample.labels.get("reason") == reason
            ):
                return float(sample.value)
    return -1.0


def test_refund_failure_metrics_are_zero_initialized() -> None:
    init_refund_metrics()
    for reason in PAYMENT_REFUND_FAILURE_REASONS:
        assert _metric_value(reason) >= 0.0


def test_request_refund_idempotency_and_guards(db_session: Session) -> None:
    _seed_paid_order(db_session, order_id=7001, amount_minor=3000)

    # Неоплаченный заказ -> 409
    r_unpaid = client.post(
        "/internal/payments/orders/99999/refund",
        json={"amount_minor": 3000, "currency": "EUR"},
        headers=INTERNAL_HEADERS,
    )
    assert r_unpaid.status_code == 409

    # Частичный возврат запрещён -> 400
    r_partial = client.post(
        "/internal/payments/orders/7001/refund",
        json={"amount_minor": 1500, "currency": "EUR"},
        headers=INTERNAL_HEADERS,
    )
    assert r_partial.status_code == 400

    # Полный возврат -> 200 pending
    r1 = client.post(
        "/internal/payments/orders/7001/refund",
        json={"amount_minor": 3000, "currency": "EUR"},
        headers=INTERNAL_HEADERS,
    )
    assert r1.status_code == 200
    assert r1.json()["status"] == "pending"

    # Повторный запрос -> та же запись
    r2 = client.post(
        "/internal/payments/orders/7001/refund",
        json={"amount_minor": 3000, "currency": "EUR"},
        headers=INTERNAL_HEADERS,
    )
    assert r2.status_code == 200
    assert r2.json()["refund_id"] == r1.json()["refund_id"]

    rows = db_session.scalars(
        select(PaymentRefund).where(PaymentRefund.order_id == 7001)
    ).all()
    assert len(rows) == 1


def test_process_refund_timeout_retry_and_same_idempotency_key(
    session_factory: sessionmaker[Session],
) -> None:
    with session_factory() as session:
        _seed_paid_order(
            session, order_id=7002, amount_minor=4200, payment_intent_id="pi_7002"
        )
    r = client.post(
        "/internal/payments/orders/7002/refund",
        json={"amount_minor": 4200, "currency": "EUR"},
        headers=INTERNAL_HEADERS,
    )
    refund_id = r.json()["refund_id"]

    mock_stripe = MagicMock()
    mock_stripe.create_refund.side_effect = [
        stripe.APIConnectionError("network timeout"),
        {"id": "re_7002", "status": "succeeded", "payment_intent": "pi_7002"},
    ]

    before_timeout = _metric_value("timeout")
    t0 = datetime.datetime.now(datetime.UTC)
    with session_factory() as session:
        svc = PaymentService(
            repository=PaymentRepository(session),
            session=session,
            stripe_client=mock_stripe,
            refund_max_retries=3,
            refund_retry_delay_seconds=5.0,
        )
        assert svc.process_single_refund(refund_id, now=t0) == "retry_scheduled"

    assert _metric_value("timeout") == before_timeout + 1.0

    # Повтор после retry_delay с ТЕМ ЖЕ idempotency_key
    t1 = t0 + datetime.timedelta(seconds=6)
    with session_factory() as session:
        svc = PaymentService(
            repository=PaymentRepository(session),
            session=session,
            stripe_client=mock_stripe,
            refund_max_retries=3,
            refund_retry_delay_seconds=5.0,
        )
        assert svc.process_single_refund(refund_id, now=t1) == "succeeded"

    assert mock_stripe.create_refund.call_count == 2
    key1 = mock_stripe.create_refund.call_args_list[0].kwargs["idempotency_key"]
    key2 = mock_stripe.create_refund.call_args_list[1].kwargs["idempotency_key"]
    assert key1 == key2

    with session_factory() as session:
        ev = session.scalars(
            select(PaymentOutboxEvent).where(
                PaymentOutboxEvent.order_id == 7002,
                PaymentOutboxEvent.event_type == "payment.refunded",
            )
        ).all()
        assert len(ev) == 1
        assert ev[0].payload["stripe_refund_id"] == "re_7002"


def test_refund_permanent_error_and_late_succeeded_webhook(
    session_factory: sessionmaker[Session],
) -> None:
    with session_factory() as session:
        _seed_paid_order(
            session, order_id=7003, amount_minor=6000, payment_intent_id="pi_7003"
        )
    r = client.post(
        "/internal/payments/orders/7003/refund",
        json={"amount_minor": 6000, "currency": "EUR"},
        headers=INTERNAL_HEADERS,
    )
    refund_id = r.json()["refund_id"]

    mock_stripe = MagicMock()
    mock_stripe.create_refund.side_effect = stripe.InvalidRequestError(
        "charge already disputed", param="payment_intent"
    )
    before_perm = _metric_value("stripe_permanent_error")

    with session_factory() as session:
        svc = PaymentService(
            repository=PaymentRepository(session),
            session=session,
            stripe_client=mock_stripe,
        )
        assert svc.process_single_refund(refund_id) == "failed"

    assert _metric_value("stripe_permanent_error") == before_perm + 1.0

    # Поздний webhook refund.updated (succeeded) после локальной ошибки -> фиксируется discrepancy и refunded
    webhook_event: dict[str, Any] = {
        "id": "evt_late_refund_7003",
        "type": "refund.updated",
        "livemode": False,
        "data": {
            "object": {
                "id": "re_late_7003",
                "status": "succeeded",
                "payment_intent": "pi_7003",
                "livemode": False,
                "metadata": {"order_id": "7003"},
            }
        },
    }
    mock_stripe.construct_webhook_event.return_value = webhook_event

    with session_factory() as session:
        svc = PaymentService(
            repository=PaymentRepository(session),
            session=session,
            stripe_client=mock_stripe,
        )
        res = svc.process_stripe_webhook(
            json.dumps(webhook_event).encode("utf-8"), "t=1,v1=sig"
        )
        assert res["status"] == "refunded"
        # Повтор webhook идемпотентен
        res_dup = svc.process_stripe_webhook(
            json.dumps(webhook_event).encode("utf-8"), "t=1,v1=sig"
        )
        assert res_dup["status"] == "already_processed"

    with session_factory() as session:
        refund = session.get(PaymentRefund, refund_id)
        assert refund is not None and refund.status == "succeeded"
        disc = session.scalars(
            select(PaymentDiscrepancy).where(
                PaymentDiscrepancy.order_id == 7003,
                PaymentDiscrepancy.reason == "late_refund_succeeded_after_failure",
            )
        ).all()
        assert len(disc) == 1
        refunded_outbox = session.scalars(
            select(PaymentOutboxEvent).where(
                PaymentOutboxEvent.order_id == 7003,
                PaymentOutboxEvent.event_type == "payment.refunded",
            )
        ).all()
        assert len(refunded_outbox) == 1
