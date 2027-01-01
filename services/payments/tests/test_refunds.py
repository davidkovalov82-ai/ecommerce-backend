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
from app.metrics import (
    PAYMENT_REFUND_FAILURE_REASONS,
    init_refund_metrics,
    set_refund_backlog_metrics,
)
from app.models import (
    PaymentAttempt,
    PaymentDiscrepancy,
    PaymentOutboxEvent,
    PaymentRefund,
    PaymentRefundAuditLog,
    StripeCheckoutSession,
)
from app.repository import PaymentRepository
from app.service import PaymentService
from app.stripe_client import StripeNotConfigured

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
        {
            "id": "re_7002",
            "status": "succeeded",
            "amount": 4200,
            "currency": "eur",
            "payment_intent": "pi_7002",
        },
    ]

    before_timeout = _metric_value("timeout")
    t0 = datetime.datetime.now(datetime.UTC)
    with session_factory() as session:
        svc = PaymentService(
            repository=PaymentRepository(session),
            session=session,
            stripe_client=mock_stripe,
            refund_retry_delay_seconds=5.0,
            refund_retry_max_delay_seconds=3600.0,
            jitter_fn=lambda _a, _b: 1.0,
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
            refund_retry_delay_seconds=5.0,
            refund_retry_max_delay_seconds=3600.0,
            jitter_fn=lambda _a, _b: 1.0,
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
                "amount": 6000,
                "currency": "eur",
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


def test_refund_retries_beyond_old_limit_with_backoff_jitter_and_recovers_once(
    session_factory: sessionmaker[Session],
) -> None:
    """Временные ошибки и таймауты повторяются с растущей паузой (<= 1ч) и jitter более 3 суток, без перехода в failed."""
    with session_factory() as session:
        _seed_paid_order(
            session, order_id=7010, amount_minor=5000, payment_intent_id="pi_7010"
        )
    r = client.post(
        "/internal/payments/orders/7010/refund",
        json={"amount_minor": 5000, "currency": "EUR"},
        headers=INTERNAL_HEADERS,
    )
    refund_id = r.json()["refund_id"]

    mock_stripe = MagicMock()
    mock_stripe.create_refund.side_effect = [
        stripe.APIConnectionError("outage 1"),
        stripe.RateLimitError("rate limited"),
        TimeoutError("socket timeout"),
        stripe.APIError("503 upstream"),
        stripe.APIConnectionError("outage 5"),
        stripe.APIConnectionError("outage 6"),
        stripe.APIConnectionError("outage 7"),
        stripe.APIConnectionError("outage 8"),
    ]
    mock_stripe.list_refunds.return_value = []

    jitter_values = iter([0.80, 0.90, 0.75, 0.95, 0.85, 0.78, 0.92, 0.88])
    delays: list[float] = []
    now = datetime.datetime.now(datetime.UTC)

    for _ in range(8):
        with session_factory() as session:
            svc = PaymentService(
                repository=PaymentRepository(session),
                session=session,
                stripe_client=mock_stripe,
                refund_retry_delay_seconds=60.0,
                refund_retry_max_delay_seconds=3600.0,
                stripe_idempotency_window_seconds=82800,
                jitter_fn=lambda _a, _b: next(jitter_values),
            )
            assert svc.process_single_refund(refund_id, now=now) == "retry_scheduled"
            ref = session.get(PaymentRefund, refund_id)
            assert ref is not None
            assert ref.status == "pending_confirmation"
            delay = (ref.next_retry_at - now).total_seconds()
            delays.append(delay)
            assert 0 < delay <= 3600.0
            now = ref.next_retry_at + datetime.timedelta(seconds=1)

    assert delays[0] < delays[2] < delays[-1]
    assert delays[-1] <= 3600.0
    # Прокручиваем время > 3 суток -> возврат всё ещё НЕ failed, при восстановлении Stripe завершается 1 раз
    recovered_at = now + datetime.timedelta(days=3, hours=2)
    mock_stripe.list_refunds.return_value = []
    mock_stripe.create_refund.side_effect = [
        {
            "id": "re_7010_ok",
            "status": "succeeded",
            "amount": 5000,
            "currency": "eur",
            "payment_intent": "pi_7010",
        }
    ]
    with session_factory() as session:
        svc = PaymentService(
            repository=PaymentRepository(session),
            session=session,
            stripe_client=mock_stripe,
            refund_retry_delay_seconds=60.0,
            refund_retry_max_delay_seconds=3600.0,
            stripe_idempotency_window_seconds=82800,
        )
        assert svc.process_single_refund(refund_id, now=recovered_at) == "succeeded"

    keys = [
        c.kwargs["idempotency_key"] for c in mock_stripe.create_refund.call_args_list
    ]
    assert len(set(keys)) == 1
    with session_factory() as session:
        outbox = session.scalars(
            select(PaymentOutboxEvent).where(
                PaymentOutboxEvent.order_id == 7010,
                PaymentOutboxEvent.event_type == "payment.refunded",
            )
        ).all()
        assert len(outbox) == 1


def test_refund_config_error_is_retryable_and_resumes_after_key_fix(
    session_factory: sessionmaker[Session],
) -> None:
    with session_factory() as session:
        _seed_paid_order(
            session, order_id=7011, amount_minor=3300, payment_intent_id="pi_7011"
        )
    r = client.post(
        "/internal/payments/orders/7011/refund",
        json={"amount_minor": 3300, "currency": "EUR"},
        headers=INTERNAL_HEADERS,
    )
    refund_id = r.json()["refund_id"]

    mock_stripe = MagicMock()
    mock_stripe.create_refund.side_effect = [
        StripeNotConfigured("missing key"),
        stripe.AuthenticationError("invalid api key"),
        {
            "id": "re_7011_ok",
            "status": "succeeded",
            "amount": 3300,
            "currency": "eur",
            "payment_intent": "pi_7011",
        },
    ]
    before_cfg = _metric_value("config_error")
    t = datetime.datetime.now(datetime.UTC)
    for _ in range(2):
        with session_factory() as session:
            svc = PaymentService(
                repository=PaymentRepository(session),
                session=session,
                stripe_client=mock_stripe,
                refund_retry_delay_seconds=5.0,
                jitter_fn=lambda _a, _b: 1.0,
            )
            assert svc.process_single_refund(refund_id, now=t) == "retry_scheduled"
            ref = session.get(PaymentRefund, refund_id)
            assert ref is not None and ref.status == "pending_confirmation"
            t = ref.next_retry_at + datetime.timedelta(seconds=1)

    assert _metric_value("config_error") == before_cfg + 2.0

    with session_factory() as session:
        svc = PaymentService(
            repository=PaymentRepository(session),
            session=session,
            stripe_client=mock_stripe,
            refund_retry_delay_seconds=5.0,
            jitter_fn=lambda _a, _b: 1.0,
        )
        assert svc.process_single_refund(refund_id, now=t) == "succeeded"


def test_refund_pending_polling_backs_off_progressively(
    session_factory: sessionmaker[Session],
) -> None:
    with session_factory() as session:
        _seed_paid_order(
            session, order_id=7012, amount_minor=2100, payment_intent_id="pi_7012"
        )
    r = client.post(
        "/internal/payments/orders/7012/refund",
        json={"amount_minor": 2100, "currency": "EUR"},
        headers=INTERNAL_HEADERS,
    )
    refund_id = r.json()["refund_id"]

    mock_stripe = MagicMock()
    mock_stripe.create_refund.return_value = {
        "id": "re_7012_p",
        "status": "pending",
        "amount": 2100,
        "currency": "eur",
        "payment_intent": "pi_7012",
    }
    mock_stripe.retrieve_refund.return_value = {
        "id": "re_7012_p",
        "status": "pending",
        "amount": 2100,
        "currency": "eur",
        "payment_intent": "pi_7012",
    }

    now = datetime.datetime.now(datetime.UTC)
    observed_delays: list[float] = []
    for _ in range(4):
        with session_factory() as session:
            svc = PaymentService(
                repository=PaymentRepository(session),
                session=session,
                stripe_client=mock_stripe,
                refund_retry_delay_seconds=10.0,
                refund_retry_max_delay_seconds=3600.0,
                jitter_fn=lambda _a, _b: 1.0,
            )
            assert (
                svc.process_single_refund(refund_id, now=now) == "pending_confirmation"
            )
            ref = session.get(PaymentRefund, refund_id)
            assert ref is not None
            delay = (ref.next_retry_at - now).total_seconds()
            observed_delays.append(delay)
            now = ref.next_retry_at + datetime.timedelta(seconds=1)

    assert observed_delays == [10.0, 20.0, 40.0, 80.0]


def test_refund_retry_after_idempotency_window_checks_stripe_and_avoids_duplicate(
    session_factory: sessionmaker[Session],
) -> None:
    with session_factory() as session:
        _seed_paid_order(
            session, order_id=7013, amount_minor=4500, payment_intent_id="pi_7013"
        )
    r = client.post(
        "/internal/payments/orders/7013/refund",
        json={"amount_minor": 4500, "currency": "EUR"},
        headers=INTERNAL_HEADERS,
    )
    refund_id = r.json()["refund_id"]

    t0 = datetime.datetime.now(datetime.UTC)
    mock_stripe = MagicMock()
    mock_stripe.create_refund.side_effect = stripe.APIConnectionError("timeout")
    with session_factory() as session:
        svc = PaymentService(
            repository=PaymentRepository(session),
            session=session,
            stripe_client=mock_stripe,
            stripe_idempotency_window_seconds=82800,
        )
        assert svc.process_single_refund(refund_id, now=t0) == "retry_scheduled"

    # Повтор спустя 25 часов (idempotency key мог истечь в Stripe) -> сначала list_refunds, БЕЗ второго create_refund!
    t_late = t0 + datetime.timedelta(hours=25)
    mock_stripe.create_refund.reset_mock()
    mock_stripe.list_refunds.return_value = [
        {
            "id": "re_7013_existing",
            "status": "succeeded",
            "amount": 4500,
            "currency": "eur",
            "payment_intent": "pi_7013",
        }
    ]
    with session_factory() as session:
        svc = PaymentService(
            repository=PaymentRepository(session),
            session=session,
            stripe_client=mock_stripe,
            stripe_idempotency_window_seconds=82800,
        )
        assert svc.process_single_refund(refund_id, now=t_late) == "succeeded"

    assert mock_stripe.list_refunds.call_count == 1
    assert mock_stripe.create_refund.call_count == 0


def test_refund_charge_already_refunded_reconciles_without_failure_metric(
    session_factory: sessionmaker[Session],
) -> None:
    with session_factory() as session:
        _seed_paid_order(
            session, order_id=7014, amount_minor=2900, payment_intent_id="pi_7014"
        )
    r = client.post(
        "/internal/payments/orders/7014/refund",
        json={"amount_minor": 2900, "currency": "EUR"},
        headers=INTERNAL_HEADERS,
    )
    refund_id = r.json()["refund_id"]

    mock_stripe = MagicMock()
    mock_stripe.create_refund.side_effect = stripe.InvalidRequestError(
        "Charge has already been refunded.",
        param="charge",
        code="charge_already_refunded",
    )
    mock_stripe.list_refunds.return_value = [
        {
            "id": "re_7014_already",
            "status": "succeeded",
            "amount": 2900,
            "currency": "eur",
            "payment_intent": "pi_7014",
        }
    ]
    before_perm = _metric_value("stripe_permanent_error")
    with session_factory() as session:
        svc = PaymentService(
            repository=PaymentRepository(session),
            session=session,
            stripe_client=mock_stripe,
        )
        assert svc.process_single_refund(refund_id) == "succeeded"

    assert _metric_value("stripe_permanent_error") == before_perm
    assert mock_stripe.list_refunds.call_count == 1


def test_partial_manual_refund_and_currency_mismatch_do_not_close_order(
    session_factory: sessionmaker[Session],
) -> None:
    with session_factory() as session:
        _seed_paid_order(
            session, order_id=7015, amount_minor=5000, payment_intent_id="pi_7015"
        )
    client.post(
        "/internal/payments/orders/7015/refund",
        json={"amount_minor": 5000, "currency": "EUR"},
        headers=INTERNAL_HEADERS,
    )

    mock_stripe = MagicMock()
    before_mismatch = _metric_value("amount_mismatch")

    # 1) Частичный ручной возврат 2000 из 5000 EUR -> НЕ закрывает заказ
    partial_evt = {
        "id": "evt_part_7015",
        "type": "refund.updated",
        "livemode": False,
        "data": {
            "object": {
                "id": "re_part_7015_1",
                "status": "succeeded",
                "amount": 2000,
                "currency": "eur",
                "payment_intent": "pi_7015",
                "livemode": False,
                "metadata": {"order_id": "7015"},
            }
        },
    }
    mock_stripe.construct_webhook_event.return_value = partial_evt
    mock_stripe.list_refunds.return_value = [partial_evt["data"]["object"]]
    with session_factory() as session:
        svc = PaymentService(
            repository=PaymentRepository(session),
            session=session,
            stripe_client=mock_stripe,
        )
        res = svc.process_stripe_webhook(
            json.dumps(partial_evt).encode("utf-8"), "t=1,v1=sig"
        )
        assert res["status"] == "discrepancy"

    # 2) Несовпадение валюты -> НЕ закрывает заказ
    usd_evt = {
        "id": "evt_usd_7015",
        "type": "refund.updated",
        "livemode": False,
        "data": {
            "object": {
                "id": "re_usd_7015",
                "status": "succeeded",
                "amount": 5000,
                "currency": "usd",
                "payment_intent": "pi_7015",
                "livemode": False,
                "metadata": {"order_id": "7015"},
            }
        },
    }
    mock_stripe.construct_webhook_event.return_value = usd_evt
    mock_stripe.list_refunds.return_value = [usd_evt["data"]["object"]]
    with session_factory() as session:
        svc = PaymentService(
            repository=PaymentRepository(session),
            session=session,
            stripe_client=mock_stripe,
        )
        res = svc.process_stripe_webhook(
            json.dumps(usd_evt).encode("utf-8"), "t=1,v1=sig"
        )
        assert res["status"] == "discrepancy"

    assert _metric_value("amount_mismatch") == before_mismatch + 2.0
    with session_factory() as session:
        assert (
            session.scalars(
                select(PaymentOutboxEvent).where(
                    PaymentOutboxEvent.order_id == 7015,
                    PaymentOutboxEvent.event_type == "payment.refunded",
                )
            ).all()
            == []
        )
        discs = session.scalars(
            select(PaymentDiscrepancy).where(
                PaymentDiscrepancy.order_id == 7015,
                PaymentDiscrepancy.source == "refund",
            )
        ).all()
        assert {d.reason for d in discs} >= {
            "partial_refund_amount_mismatch",
            "refund_currency_mismatch",
        }

    # 3) Довыплата оставшихся 3000 EUR -> сумма 2000 + 3000 == 5000 EUR -> закрываем!
    rest_evt = {
        "id": "evt_rest_7015",
        "type": "refund.updated",
        "livemode": False,
        "data": {
            "object": {
                "id": "re_part_7015_2",
                "status": "succeeded",
                "amount": 3000,
                "currency": "eur",
                "payment_intent": "pi_7015",
                "livemode": False,
                "metadata": {"order_id": "7015"},
            }
        },
    }
    mock_stripe.construct_webhook_event.return_value = rest_evt
    mock_stripe.list_refunds.return_value = [
        partial_evt["data"]["object"],
        rest_evt["data"]["object"],
    ]
    with session_factory() as session:
        svc = PaymentService(
            repository=PaymentRepository(session),
            session=session,
            stripe_client=mock_stripe,
        )
        res = svc.process_stripe_webhook(
            json.dumps(rest_evt).encode("utf-8"), "t=1,v1=sig"
        )
        assert res["status"] == "refunded"


def test_refund_failed_after_succeeded_records_discrepancy_alert_and_shows_in_admin(
    session_factory: sessionmaker[Session],
) -> None:
    with session_factory() as session:
        _seed_paid_order(
            session, order_id=7016, amount_minor=4000, payment_intent_id="pi_7016"
        )
    r = client.post(
        "/internal/payments/orders/7016/refund",
        json={"amount_minor": 4000, "currency": "EUR"},
        headers=INTERNAL_HEADERS,
    )
    refund_id = r.json()["refund_id"]

    mock_stripe = MagicMock()
    mock_stripe.create_refund.return_value = {
        "id": "re_7016",
        "status": "succeeded",
        "amount": 4000,
        "currency": "eur",
        "payment_intent": "pi_7016",
    }
    with session_factory() as session:
        svc = PaymentService(
            repository=PaymentRepository(session),
            session=session,
            stripe_client=mock_stripe,
        )
        assert svc.process_single_refund(refund_id) == "succeeded"

    before_after_succ = _metric_value("refund_failed_after_succeeded")
    fail_evt = {
        "id": "evt_fail_after_7016",
        "type": "refund.failed",
        "livemode": False,
        "data": {
            "object": {
                "id": "re_7016",
                "status": "failed",
                "amount": 4000,
                "currency": "eur",
                "failure_reason": "insufficient_funds",
                "payment_intent": "pi_7016",
                "livemode": False,
                "metadata": {"order_id": "7016"},
            }
        },
    }
    mock_stripe.construct_webhook_event.return_value = fail_evt
    with session_factory() as session:
        svc = PaymentService(
            repository=PaymentRepository(session),
            session=session,
            stripe_client=mock_stripe,
        )
        res = svc.process_stripe_webhook(
            json.dumps(fail_evt).encode("utf-8"), "t=1,v1=sig"
        )
        assert res["status"] == "discrepancy"

    assert _metric_value("refund_failed_after_succeeded") == before_after_succ + 1.0

    with session_factory() as session:
        svc = PaymentService(
            repository=PaymentRepository(session),
            session=session,
            stripe_client=mock_stripe,
        )
        rows = svc.admin_inspect_refunds(actor="ops-test")
        row = next(x for x in rows if x["order_id"] == 7016)
        assert any(
            d["reason"] == "refund_failed_after_succeeded" for d in row["discrepancies"]
        )
        assert (
            len(
                session.scalars(
                    select(PaymentOutboxEvent).where(
                        PaymentOutboxEvent.order_id == 7016,
                        PaymentOutboxEvent.event_type == "payment.refunded",
                    )
                ).all()
            )
            == 1
        )
        assert (
            len(
                session.scalars(
                    select(PaymentOutboxEvent).where(
                        PaymentOutboxEvent.order_id == 7016,
                        PaymentOutboxEvent.event_type == "payment.refund_failed",
                    )
                ).all()
            )
            == 1
        )


def test_charge_refunded_triggers_stripe_fetch_outside_tx_and_keeps_pending_open(
    session_factory: sessionmaker[Session],
) -> None:
    with session_factory() as session:
        _seed_paid_order(
            session, order_id=7017, amount_minor=3500, payment_intent_id="pi_7017"
        )
    client.post(
        "/internal/payments/orders/7017/refund",
        json={"amount_minor": 3500, "currency": "EUR"},
        headers=INTERNAL_HEADERS,
    )

    charge_evt = {
        "id": "evt_chg_7017_1",
        "type": "charge.refunded",
        "livemode": False,
        "data": {
            "object": {
                "id": "ch_7017",
                "refunded": True,
                "amount_refunded": 3500,
                "currency": "eur",
                "payment_intent": "pi_7017",
                "livemode": False,
                "metadata": {"order_id": "7017"},
            }
        },
    }
    mock_stripe = MagicMock()
    mock_stripe.construct_webhook_event.return_value = charge_evt
    tx_states: list[bool] = []

    with session_factory() as session:

        def _list_pending(
            *, payment_intent: str, limit: int = 100
        ) -> list[dict[str, Any]]:
            tx_states.append(session.in_transaction())
            return [
                {
                    "id": "re_7017_pend",
                    "status": "pending",
                    "amount": 3500,
                    "currency": "eur",
                    "payment_intent": payment_intent,
                }
            ]

        mock_stripe.list_refunds.side_effect = _list_pending
        svc = PaymentService(
            repository=PaymentRepository(session),
            session=session,
            stripe_client=mock_stripe,
        )
        res = svc.process_stripe_webhook(
            json.dumps(charge_evt).encode("utf-8"), "t=1,v1=sig"
        )
        assert res["status"] == "pending_confirmation"

    assert tx_states == [False], (
        f"Expected DB tx closed during Stripe call, got {tx_states}"
    )
    with session_factory() as session:
        ref = session.scalars(
            select(PaymentRefund).where(PaymentRefund.order_id == 7017)
        ).one()
        assert ref.status == "pending_confirmation"
        assert (
            session.scalars(
                select(PaymentOutboxEvent).where(
                    PaymentOutboxEvent.order_id == 7017,
                    PaymentOutboxEvent.event_type == "payment.refunded",
                )
            ).all()
            == []
        )


def test_admin_inspect_and_retry_reconciles_first_and_logs_audit(
    session_factory: sessionmaker[Session],
) -> None:
    with session_factory() as session:
        _seed_paid_order(
            session, order_id=7018, amount_minor=2700, payment_intent_id="pi_7018"
        )
    client.post(
        "/internal/payments/orders/7018/refund",
        json={"amount_minor": 2700, "currency": "EUR"},
        headers=INTERNAL_HEADERS,
    )

    mock_stripe = MagicMock()
    # 1) Inspect не вызывает create_refund и пишет audit log
    with session_factory() as session:
        svc = PaymentService(
            repository=PaymentRepository(session),
            session=session,
            stripe_client=mock_stripe,
        )
        rows = svc.admin_inspect_refunds(actor="alice", order_id=7018)
        assert len(rows) == 1
        assert mock_stripe.create_refund.call_count == 0

    # 2) Retry находит уже успешный refund в Stripe -> синхронизирует БЕЗ create_refund
    mock_stripe.list_refunds.return_value = [
        {
            "id": "re_7018_done",
            "status": "succeeded",
            "amount": 2700,
            "currency": "eur",
            "payment_intent": "pi_7018",
        }
    ]
    with session_factory() as session:
        svc = PaymentService(
            repository=PaymentRepository(session),
            session=session,
            stripe_client=mock_stripe,
        )
        res = svc.admin_retry_refund(
            order_id=7018, actor="alice", reason="check stripe"
        )
        assert res["outcome"] == "synced_succeeded"
        assert res["created_new_refund"] is False
        assert mock_stripe.create_refund.call_count == 0

    # 3) Второй заказ без возврата в Stripe -> retry безопасно создаёт 1 возврат
    with session_factory() as session:
        _seed_paid_order(
            session, order_id=7019, amount_minor=1800, payment_intent_id="pi_7019"
        )
    client.post(
        "/internal/payments/orders/7019/refund",
        json={"amount_minor": 1800, "currency": "EUR"},
        headers=INTERNAL_HEADERS,
    )
    mock_stripe.list_refunds.return_value = []
    mock_stripe.create_refund.return_value = {
        "id": "re_7019_new",
        "status": "succeeded",
        "amount": 1800,
        "currency": "eur",
        "payment_intent": "pi_7019",
    }
    with session_factory() as session:
        svc = PaymentService(
            repository=PaymentRepository(session),
            session=session,
            stripe_client=mock_stripe,
        )
        res2 = svc.admin_retry_refund(order_id=7019, actor="bob", reason="retry outage")
        assert res2["outcome"] == "created_refund"
        assert res2["created_new_refund"] is True
        assert mock_stripe.create_refund.call_count == 1

    with session_factory() as session:
        logs = session.scalars(select(PaymentRefundAuditLog)).all()
        assert {(x.actor, x.action, x.outcome) for x in logs} >= {
            ("alice", "inspect", "found_1"),
            ("alice", "retry", "synced_succeeded"),
            ("bob", "retry", "created_refund"),
        }


def _gauge_value(metric_name: str, service: str = "payments") -> float:
    body = generate_latest().decode("utf-8")
    for fam in text_string_to_metric_families(body):
        for sample in fam.samples:
            if sample.name == metric_name and sample.labels.get("service") == service:
                return float(sample.value)
    return -1.0


def test_admin_retry_replaces_old_failed_id_and_worker_completes_new_refund(
    session_factory: sessionmaker[Session],
) -> None:
    """Старый failed -> ручной повтор -> новый pending (stripe_refund_id обновлён, старый в audit) -> worker -> новый succeeded."""
    with session_factory() as session:
        _seed_paid_order(
            session, order_id=7020, amount_minor=3000, payment_intent_id="pi_7020"
        )
    r = client.post(
        "/internal/payments/orders/7020/refund",
        json={"amount_minor": 3000, "currency": "EUR"},
        headers=INTERNAL_HEADERS,
    )
    refund_id = r.json()["refund_id"]

    mock_stripe = MagicMock()
    mock_stripe.create_refund.return_value = {
        "id": "re_old_7020",
        "status": "failed",
        "amount": 3000,
        "currency": "eur",
        "failure_reason": "expired_or_canceled_card",
        "payment_intent": "pi_7020",
    }
    with session_factory() as session:
        svc = PaymentService(
            repository=PaymentRepository(session),
            session=session,
            stripe_client=mock_stripe,
        )
        assert svc.process_single_refund(refund_id) == "failed"

    # Ручной повтор: Stripe возвращает старый failed + создаётся новый pending
    mock_stripe.list_refunds.return_value = [
        {
            "id": "re_old_7020",
            "status": "failed",
            "amount": 3000,
            "currency": "eur",
            "payment_intent": "pi_7020",
        }
    ]
    mock_stripe.create_refund.return_value = {
        "id": "re_new_7020",
        "status": "pending",
        "amount": 3000,
        "currency": "eur",
        "payment_intent": "pi_7020",
    }
    with session_factory() as session:
        svc = PaymentService(
            repository=PaymentRepository(session),
            session=session,
            stripe_client=mock_stripe,
        )
        res = svc.admin_retry_refund(order_id=7020, actor="ops", reason="manual retry")
        assert res["outcome"] == "retry_pending"
        assert res["stripe_refund_id"] == "re_new_7020"
        ref = session.get(PaymentRefund, refund_id)
        assert ref is not None
        assert ref.stripe_refund_id == "re_new_7020"
        assert "re_old_7020" in ref.superseded_stripe_refund_ids
        assert ref.status == "pending_confirmation"
        audit = session.scalars(
            select(PaymentRefundAuditLog)
            .where(PaymentRefundAuditLog.refund_id == refund_id)
            .order_by(PaymentRefundAuditLog.id.desc())
        ).first()
        assert audit is not None
        assert audit.details["previous_stripe_refund_id"] == "re_old_7020"
        ref.next_retry_at = datetime.datetime.now(datetime.UTC) - datetime.timedelta(
            seconds=1
        )
        session.commit()

    # Worker проверяет НОВЫЙ ID, а старый failed не перекрывает новый pending/succeeded
    mock_stripe.retrieve_refund.reset_mock()
    mock_stripe.retrieve_refund.return_value = {
        "id": "re_new_7020",
        "status": "pending",
        "amount": 3000,
        "currency": "eur",
        "payment_intent": "pi_7020",
    }
    mock_stripe.list_refunds.return_value = [
        {
            "id": "re_old_7020",
            "status": "failed",
            "amount": 3000,
            "currency": "eur",
            "payment_intent": "pi_7020",
        },
        {
            "id": "re_new_7020",
            "status": "pending",
            "amount": 3000,
            "currency": "eur",
            "payment_intent": "pi_7020",
        },
    ]
    with session_factory() as session:
        svc = PaymentService(
            repository=PaymentRepository(session),
            session=session,
            stripe_client=mock_stripe,
        )
        assert svc.process_single_refund(refund_id) == "pending_confirmation"
        mock_stripe.retrieve_refund.assert_called_once_with("re_new_7020")
        ref = session.get(PaymentRefund, refund_id)
        assert ref is not None
        ref.next_retry_at = datetime.datetime.now(datetime.UTC) - datetime.timedelta(
            seconds=1
        )
        session.commit()

    # Новый refund завершается succeeded
    mock_stripe.retrieve_refund.return_value = {
        "id": "re_new_7020",
        "status": "succeeded",
        "amount": 3000,
        "currency": "eur",
        "payment_intent": "pi_7020",
    }
    with session_factory() as session:
        svc = PaymentService(
            repository=PaymentRepository(session),
            session=session,
            stripe_client=mock_stripe,
        )
        assert svc.process_single_refund(refund_id) == "succeeded"
        ref = session.get(PaymentRefund, refund_id)
        assert ref is not None
        assert ref.status == "succeeded"
        assert ref.stripe_refund_id == "re_new_7020"
        outbox = session.scalars(
            select(PaymentOutboxEvent).where(
                PaymentOutboxEvent.order_id == 7020,
                PaymentOutboxEvent.event_type == "payment.refunded",
            )
        ).all()
        assert len(outbox) == 1
        assert outbox[0].payload["stripe_refund_id"] == "re_new_7020"


def test_admin_retry_timeout_reconciles_by_payment_intent_and_uses_new_idempotency_key(
    session_factory: sessionmaker[Session],
) -> None:
    """Таймаут ручного повтора: worker не проверяет старый failed, сверяет list_refunds и учитывает новый idempotency key."""
    # Сценарий A: Stripe фактически создал новый возврат во время таймаута
    with session_factory() as session:
        _seed_paid_order(
            session, order_id=7021, amount_minor=3100, payment_intent_id="pi_7021"
        )
    r = client.post(
        "/internal/payments/orders/7021/refund",
        json={"amount_minor": 3100, "currency": "EUR"},
        headers=INTERNAL_HEADERS,
    )
    refund_id = r.json()["refund_id"]

    mock_stripe = MagicMock()
    mock_stripe.create_refund.return_value = {
        "id": "re_old_7021",
        "status": "failed",
        "amount": 3100,
        "currency": "eur",
        "payment_intent": "pi_7021",
    }
    with session_factory() as session:
        svc = PaymentService(
            repository=PaymentRepository(session),
            session=session,
            stripe_client=mock_stripe,
        )
        assert svc.process_single_refund(refund_id) == "failed"

    mock_stripe.list_refunds.return_value = [
        {
            "id": "re_old_7021",
            "status": "failed",
            "amount": 3100,
            "currency": "eur",
            "payment_intent": "pi_7021",
        }
    ]
    mock_stripe.create_refund.reset_mock()
    mock_stripe.create_refund.side_effect = stripe.APIConnectionError("timeout")
    with session_factory() as session:
        svc = PaymentService(
            repository=PaymentRepository(session),
            session=session,
            stripe_client=mock_stripe,
        )
        res = svc.admin_retry_refund(order_id=7021, actor="ops", reason="timeout test")
        assert res["outcome"] == "retry_failed"
        new_key = mock_stripe.create_refund.call_args.kwargs["idempotency_key"]
        assert "_manual_" in new_key
        ref = session.get(PaymentRefund, refund_id)
        assert ref is not None
        assert ref.stripe_refund_id is None
        assert ref.idempotency_key == new_key
        assert "re_old_7021" in ref.superseded_stripe_refund_ids
        assert ref.status == "pending_confirmation"
        ref.next_retry_at = datetime.datetime.now(datetime.UTC) - datetime.timedelta(
            seconds=1
        )
        session.commit()

    mock_stripe.retrieve_refund.reset_mock()
    mock_stripe.create_refund.reset_mock()
    mock_stripe.list_refunds.return_value = [
        {
            "id": "re_old_7021",
            "status": "failed",
            "amount": 3100,
            "currency": "eur",
            "payment_intent": "pi_7021",
        },
        {
            "id": "re_created_7021",
            "status": "succeeded",
            "amount": 3100,
            "currency": "eur",
            "payment_intent": "pi_7021",
        },
    ]
    with session_factory() as session:
        svc = PaymentService(
            repository=PaymentRepository(session),
            session=session,
            stripe_client=mock_stripe,
        )
        assert svc.process_single_refund(refund_id) == "succeeded"
        assert mock_stripe.retrieve_refund.call_count == 0
        assert mock_stripe.create_refund.call_count == 0
        ref = session.get(PaymentRefund, refund_id)
        assert ref is not None and ref.stripe_refund_id == "re_created_7021"

    # Сценарий B: Stripe НЕ создал новый возврат -> worker игнорирует старый failed и повторяет с НОВЫМ idempotency_key
    with session_factory() as session:
        _seed_paid_order(
            session, order_id=7022, amount_minor=2200, payment_intent_id="pi_7022"
        )
    r2 = client.post(
        "/internal/payments/orders/7022/refund",
        json={"amount_minor": 2200, "currency": "EUR"},
        headers=INTERNAL_HEADERS,
    )
    refund_id_2 = r2.json()["refund_id"]
    mock_stripe2 = MagicMock()
    mock_stripe2.create_refund.return_value = {
        "id": "re_old_7022",
        "status": "failed",
        "amount": 2200,
        "currency": "eur",
        "payment_intent": "pi_7022",
    }
    with session_factory() as session:
        svc = PaymentService(
            repository=PaymentRepository(session),
            session=session,
            stripe_client=mock_stripe2,
        )
        assert svc.process_single_refund(refund_id_2) == "failed"

    mock_stripe2.list_refunds.return_value = [
        {
            "id": "re_old_7022",
            "status": "failed",
            "amount": 2200,
            "currency": "eur",
            "payment_intent": "pi_7022",
        }
    ]
    mock_stripe2.create_refund.reset_mock()
    mock_stripe2.create_refund.side_effect = stripe.APIConnectionError("timeout")
    with session_factory() as session:
        svc = PaymentService(
            repository=PaymentRepository(session),
            session=session,
            stripe_client=mock_stripe2,
        )
        svc.admin_retry_refund(order_id=7022, actor="ops", reason="timeout no create")
        manual_key_2 = mock_stripe2.create_refund.call_args.kwargs["idempotency_key"]
        ref2 = session.get(PaymentRefund, refund_id_2)
        assert ref2 is not None
        ref2.next_retry_at = datetime.datetime.now(datetime.UTC) - datetime.timedelta(
            seconds=1
        )
        session.commit()

    mock_stripe2.create_refund.reset_mock()
    mock_stripe2.create_refund.side_effect = [
        {
            "id": "re_retry_ok_7022",
            "status": "succeeded",
            "amount": 2200,
            "currency": "eur",
            "payment_intent": "pi_7022",
        }
    ]
    with session_factory() as session:
        svc = PaymentService(
            repository=PaymentRepository(session),
            session=session,
            stripe_client=mock_stripe2,
        )
        assert svc.process_single_refund(refund_id_2) == "succeeded"
        assert (
            mock_stripe2.create_refund.call_args.kwargs["idempotency_key"]
            == manual_key_2
        )
        ref2 = session.get(PaymentRefund, refund_id_2)
        assert ref2 is not None and ref2.stripe_refund_id == "re_retry_ok_7022"


def test_stale_refund_failed_webhook_for_old_id_ignored_before_and_after_new_success(
    session_factory: sessionmaker[Session],
) -> None:
    """Позднее refund.failed по старому ID до и после успеха нового записывается как устаревшее и не меняет новый возврат."""
    with session_factory() as session:
        _seed_paid_order(
            session, order_id=7023, amount_minor=4100, payment_intent_id="pi_7023"
        )
    r = client.post(
        "/internal/payments/orders/7023/refund",
        json={"amount_minor": 4100, "currency": "EUR"},
        headers=INTERNAL_HEADERS,
    )
    refund_id = r.json()["refund_id"]

    mock_stripe = MagicMock()
    mock_stripe.create_refund.return_value = {
        "id": "re_old_7023",
        "status": "failed",
        "amount": 4100,
        "currency": "eur",
        "payment_intent": "pi_7023",
    }
    with session_factory() as session:
        svc = PaymentService(
            repository=PaymentRepository(session),
            session=session,
            stripe_client=mock_stripe,
        )
        assert svc.process_single_refund(refund_id) == "failed"

    mock_stripe.list_refunds.return_value = [
        {
            "id": "re_old_7023",
            "status": "failed",
            "amount": 4100,
            "currency": "eur",
            "payment_intent": "pi_7023",
        }
    ]
    mock_stripe.create_refund.return_value = {
        "id": "re_new_7023",
        "status": "pending",
        "amount": 4100,
        "currency": "eur",
        "payment_intent": "pi_7023",
    }
    with session_factory() as session:
        svc = PaymentService(
            repository=PaymentRepository(session),
            session=session,
            stripe_client=mock_stripe,
        )
        res = svc.admin_retry_refund(order_id=7023, actor="ops", reason="retry")
        assert res["stripe_refund_id"] == "re_new_7023"

    before_after_succ = _metric_value("refund_failed_after_succeeded")
    before_failed = _metric_value("stripe_refund_failed")

    # 1) Поздний refund.failed по старому ID ДО успеха нового
    stale_evt_1 = {
        "id": "evt_stale_before_7023",
        "type": "refund.failed",
        "livemode": False,
        "data": {
            "object": {
                "id": "re_old_7023",
                "status": "failed",
                "amount": 4100,
                "currency": "eur",
                "payment_intent": "pi_7023",
                "livemode": False,
                "metadata": {"order_id": "7023"},
            }
        },
    }
    mock_stripe.construct_webhook_event.return_value = stale_evt_1
    with session_factory() as session:
        svc = PaymentService(
            repository=PaymentRepository(session),
            session=session,
            stripe_client=mock_stripe,
        )
        wh1 = svc.process_stripe_webhook(
            json.dumps(stale_evt_1).encode("utf-8"), "t=1,v1=sig"
        )
        assert wh1["status"] == "stale_refund_ignored"
        ref = session.get(PaymentRefund, refund_id)
        assert ref is not None
        assert ref.status == "pending_confirmation"
        assert ref.stripe_refund_id == "re_new_7023"
        ref.next_retry_at = datetime.datetime.now(datetime.UTC) - datetime.timedelta(
            seconds=1
        )
        session.commit()

    # Новый возврат завершается succeeded
    mock_stripe.retrieve_refund.return_value = {
        "id": "re_new_7023",
        "status": "succeeded",
        "amount": 4100,
        "currency": "eur",
        "payment_intent": "pi_7023",
    }
    with session_factory() as session:
        svc = PaymentService(
            repository=PaymentRepository(session),
            session=session,
            stripe_client=mock_stripe,
        )
        assert svc.process_single_refund(refund_id) == "succeeded"

    # 2) Поздний refund.failed по старому ID ПОСЛЕ успеха нового
    stale_evt_2 = {
        "id": "evt_stale_after_7023",
        "type": "refund.failed",
        "livemode": False,
        "data": stale_evt_1["data"],
    }
    mock_stripe.construct_webhook_event.return_value = stale_evt_2
    with session_factory() as session:
        svc = PaymentService(
            repository=PaymentRepository(session),
            session=session,
            stripe_client=mock_stripe,
        )
        wh2 = svc.process_stripe_webhook(
            json.dumps(stale_evt_2).encode("utf-8"), "t=1,v1=sig"
        )
        assert wh2["status"] == "stale_refund_ignored"
        assert (
            session.scalars(
                select(PaymentDiscrepancy).where(
                    PaymentDiscrepancy.order_id == 7023,
                    PaymentDiscrepancy.reason == "refund_failed_after_succeeded",
                )
            ).all()
            == []
        )
        stale_logs = session.scalars(
            select(PaymentRefundAuditLog).where(
                PaymentRefundAuditLog.order_id == 7023,
                PaymentRefundAuditLog.outcome == "stale_webhook_ignored",
            )
        ).all()
        assert len(stale_logs) == 2

    assert _metric_value("refund_failed_after_succeeded") == before_after_succ
    assert _metric_value("stripe_refund_failed") == before_failed


def test_unresolved_failed_refund_gauge_stays_nonzero_until_resolved(
    session_factory: sessionmaker[Session],
) -> None:
    """Gauge payment_refunds_unresolved_failed держится >= 1 до разрешения и падает в 0 после успеха."""
    with session_factory() as session:
        _seed_paid_order(
            session, order_id=7024, amount_minor=2600, payment_intent_id="pi_7024"
        )
    r = client.post(
        "/internal/payments/orders/7024/refund",
        json={"amount_minor": 2600, "currency": "EUR"},
        headers=INTERNAL_HEADERS,
    )
    refund_id = r.json()["refund_id"]

    mock_stripe = MagicMock()
    mock_stripe.create_refund.return_value = {
        "id": "re_old_7024",
        "status": "succeeded",
        "amount": 2600,
        "currency": "eur",
        "payment_intent": "pi_7024",
    }
    with session_factory() as session:
        repo = PaymentRepository(session)
        assert repo.get_unresolved_failed_refund_count() == 0
        svc = PaymentService(
            repository=repo, session=session, stripe_client=mock_stripe
        )
        assert svc.process_single_refund(refund_id) == "succeeded"
        assert repo.get_unresolved_failed_refund_count() == 0

    # refund.failed по текущему ID после succeeded -> count = 1, gauge = 1.0
    fail_evt = {
        "id": "evt_fail_after_7024",
        "type": "refund.failed",
        "livemode": False,
        "data": {
            "object": {
                "id": "re_old_7024",
                "status": "failed",
                "amount": 2600,
                "currency": "eur",
                "failure_reason": "insufficient_funds",
                "payment_intent": "pi_7024",
                "livemode": False,
                "metadata": {"order_id": "7024"},
            }
        },
    }
    mock_stripe.construct_webhook_event.return_value = fail_evt
    with session_factory() as session:
        repo = PaymentRepository(session)
        svc = PaymentService(
            repository=repo, session=session, stripe_client=mock_stripe
        )
        assert (
            svc.process_stripe_webhook(
                json.dumps(fail_evt).encode("utf-8"), "t=1,v1=sig"
            )["status"]
            == "discrepancy"
        )
        cnt, age, unresolved = repo.get_refund_backlog_stats()
        set_refund_backlog_metrics("payments", cnt, age, unresolved)
        assert unresolved == 1
        assert _gauge_value("payment_refunds_unresolved_failed") == 1.0

    # Пока новый возврат в pending -> unresolved остаётся 1
    mock_stripe.list_refunds.return_value = [fail_evt["data"]["object"]]
    mock_stripe.create_refund.return_value = {
        "id": "re_new_7024",
        "status": "pending",
        "amount": 2600,
        "currency": "eur",
        "payment_intent": "pi_7024",
    }
    with session_factory() as session:
        repo = PaymentRepository(session)
        svc = PaymentService(
            repository=repo, session=session, stripe_client=mock_stripe
        )
        res = svc.admin_retry_refund(order_id=7024, actor="ops", reason="resolve")
        assert res["outcome"] == "retry_pending"
        cnt, age, unresolved = repo.get_refund_backlog_stats()
        set_refund_backlog_metrics("payments", cnt, age, unresolved)
        assert unresolved == 1
        assert _gauge_value("payment_refunds_unresolved_failed") == 1.0
        ref = session.get(PaymentRefund, refund_id)
        assert ref is not None
        ref.next_retry_at = datetime.datetime.now(datetime.UTC) - datetime.timedelta(
            seconds=1
        )
        session.commit()

    # После успеха нового возврата -> unresolved становится 0, gauge = 0.0
    mock_stripe.retrieve_refund.return_value = {
        "id": "re_new_7024",
        "status": "succeeded",
        "amount": 2600,
        "currency": "eur",
        "payment_intent": "pi_7024",
    }
    with session_factory() as session:
        repo = PaymentRepository(session)
        svc = PaymentService(
            repository=repo, session=session, stripe_client=mock_stripe
        )
        assert svc.process_single_refund(refund_id) == "succeeded"
        cnt, age, unresolved = repo.get_refund_backlog_stats()
        set_refund_backlog_metrics("payments", cnt, age, unresolved)
        assert unresolved == 0
        assert _gauge_value("payment_refunds_unresolved_failed") == 0.0
