"""Бизнес логика на Payments сервиса: Checkout сесии, Stripe webhooks и сверка."""

import datetime
import logging
import random
import uuid
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from typing import Any, Literal

import stripe
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.config import (
    DEFAULT_REFUND_RETRY_MAX_DELAY_SECONDS,
    MAX_SAFE_STRIPE_IDEMPOTENCY_WINDOW_SECONDS,
    MIN_REFUND_RETRY_WINDOW_SECONDS,
    get_worker_settings,
    settings,
)
from app.logging_config import get_request_id
from app.metrics import record_refund_failure, record_refund_outcome
from app.models import (
    PaymentAttempt,
    PaymentDiscrepancy,
    PaymentOrderClosure,
    PaymentRefund,
    PaymentRefundAuditLog,
    StripeCheckoutSession,
    StripeProcessedEvent,
)

logger = logging.getLogger(__name__)
from app.repository import PaymentRepository
from app.schemas import (
    InternalCancelPaymentRequest,
    InternalCancelPaymentResponse,
    InternalCheckoutSessionRequest,
    InternalCheckoutSessionResponse,
    InternalRefundRequest,
    InternalRefundResponse,
)
from app.stripe_client import StripeClient, StripeNotConfigured


class InvalidPaymentAmount(Exception):
    """Невалидна сума спрямо ограниченията на Stripe."""


class OrderAlreadyPaid(Exception):
    """Поръчката вече има потвърдено успешно плащане."""


class AttemptTerminalError(Exception):
    """Опитът с този attempt_key вече е завършил неуспешно или е изтекъл."""


class PaymentStateConflict(Exception):
    """Конфликт със текущото състояние на платежната сесия/опит."""

    def __init__(self, current_status: str, message: str) -> None:
        self.current_status = current_status
        super().__init__(message)


class StripeServiceError(Exception):
    """Грешка или таймаут при комуникация със Stripe API."""


@dataclass(frozen=True)
class _StripeRefundSnapshot:
    refund_id: str | None
    status: str
    amount_minor: int | None
    currency: str | None
    payment_intent_id: str | None
    failure_reason: str | None


@dataclass(frozen=True)
class _StripeRefundsEvaluation:
    kind: Literal[
        "full_succeeded",
        "partial_succeeded",
        "over_refunded",
        "currency_mismatch",
        "amount_mismatch",
        "pending",
        "failed",
        "none",
    ]
    stripe_refund_id: str | None = None
    payment_intent_id: str | None = None
    actual_amount_minor: int | None = None
    actual_currency: str | None = None
    failure_reason: str | None = None
    has_pending: bool = False
    succeeded_count: int = 0


def _is_charge_already_refunded_error(exc: Exception) -> bool:
    code = getattr(exc, "code", None)
    if code == "charge_already_refunded":
        return True
    err_obj = getattr(exc, "error", None)
    if getattr(err_obj, "code", None) == "charge_already_refunded":
        return True
    return "charge_already_refunded" in str(exc).lower()


def _parse_stripe_refund_obj(obj: Any) -> _StripeRefundSnapshot:
    raw_id = _read_session_field(obj, "id", None)
    raw_status = str(_read_session_field(obj, "status", "") or "").lower()
    raw_amount = _parse_optional_int(_read_session_field(obj, "amount", None))
    raw_currency = _read_session_field(obj, "currency", None)
    raw_pi = _read_session_field(obj, "payment_intent", None)
    raw_fail = _read_session_field(obj, "failure_reason", None)
    return _StripeRefundSnapshot(
        refund_id=str(raw_id) if raw_id else None,
        status=raw_status,
        amount_minor=raw_amount,
        currency=str(raw_currency).upper() if raw_currency else None,
        payment_intent_id=str(raw_pi) if raw_pi else None,
        failure_reason=str(raw_fail) if raw_fail else None,
    )


def _evaluate_stripe_refunds(
    *,
    expected_amount_minor: int,
    expected_currency: str,
    preferred_refund_id: str | None,
    stripe_refunds: Sequence[Any],
    ignored_failed_refund_ids: set[str] | frozenset[str] = frozenset(),
) -> _StripeRefundsEvaluation:
    expected_cur = expected_currency.upper()
    seen_ids: set[str] = set()
    parsed: list[_StripeRefundSnapshot] = []
    for raw in stripe_refunds:
        snap = _parse_stripe_refund_obj(raw)
        if snap.refund_id is not None:
            if snap.refund_id in seen_ids:
                continue
            seen_ids.add(snap.refund_id)
        parsed.append(snap)

    succeeded = [r for r in parsed if r.status == "succeeded"]
    pending = [r for r in parsed if r.status in ("pending", "requires_action")]
    failed = [
        r
        for r in parsed
        if r.status in ("failed", "canceled")
        and r.refund_id not in ignored_failed_refund_ids
    ]

    def _pick(items: list[_StripeRefundSnapshot]) -> _StripeRefundSnapshot:
        if preferred_refund_id:
            for item in items:
                if item.refund_id == preferred_refund_id:
                    return item
        return items[0]

    if succeeded:
        chosen = _pick(succeeded)
        total = 0
        for item in succeeded:
            if item.amount_minor is None or item.amount_minor < 0:
                return _StripeRefundsEvaluation(
                    kind="amount_mismatch",
                    stripe_refund_id=chosen.refund_id,
                    payment_intent_id=chosen.payment_intent_id,
                    actual_amount_minor=item.amount_minor,
                    actual_currency=item.currency,
                    has_pending=bool(pending),
                    succeeded_count=len(succeeded),
                )
            if not item.currency or item.currency != expected_cur:
                return _StripeRefundsEvaluation(
                    kind="currency_mismatch",
                    stripe_refund_id=chosen.refund_id,
                    payment_intent_id=chosen.payment_intent_id,
                    actual_amount_minor=item.amount_minor,
                    actual_currency=item.currency,
                    has_pending=bool(pending),
                    succeeded_count=len(succeeded),
                )
            total += item.amount_minor

        if total == expected_amount_minor:
            return _StripeRefundsEvaluation(
                kind="full_succeeded",
                stripe_refund_id=chosen.refund_id,
                payment_intent_id=chosen.payment_intent_id,
                actual_amount_minor=total,
                actual_currency=expected_cur,
                has_pending=bool(pending),
                succeeded_count=len(succeeded),
            )
        if total < expected_amount_minor:
            return _StripeRefundsEvaluation(
                kind="partial_succeeded",
                stripe_refund_id=chosen.refund_id,
                payment_intent_id=chosen.payment_intent_id,
                actual_amount_minor=total,
                actual_currency=expected_cur,
                has_pending=bool(pending),
                succeeded_count=len(succeeded),
            )
        return _StripeRefundsEvaluation(
            kind="over_refunded",
            stripe_refund_id=chosen.refund_id,
            payment_intent_id=chosen.payment_intent_id,
            actual_amount_minor=total,
            actual_currency=expected_cur,
            has_pending=bool(pending),
            succeeded_count=len(succeeded),
        )

    if pending:
        chosen = _pick(pending)
        return _StripeRefundsEvaluation(
            kind="pending",
            stripe_refund_id=chosen.refund_id,
            payment_intent_id=chosen.payment_intent_id,
            actual_amount_minor=chosen.amount_minor,
            actual_currency=chosen.currency,
            has_pending=True,
        )

    if failed:
        chosen = _pick(failed)
        return _StripeRefundsEvaluation(
            kind="failed",
            stripe_refund_id=chosen.refund_id,
            payment_intent_id=chosen.payment_intent_id,
            actual_amount_minor=chosen.amount_minor,
            actual_currency=chosen.currency,
            failure_reason=chosen.failure_reason or chosen.status,
        )

    return _StripeRefundsEvaluation(kind="none")


class PaymentService:
    """Управлява платежните опити, Stripe Checkout сесиите и Payment Outbox събитията."""

    def __init__(
        self,
        *,
        repository: PaymentRepository,
        session: Session,
        stripe_client: StripeClient | None = None,
        refund_retry_delay_seconds: float | None = None,
        refund_retry_max_delay_seconds: float | None = None,
        refund_retry_window_seconds: int | None = None,
        stripe_idempotency_window_seconds: int | None = None,
        jitter_fn: Callable[[float, float], float] | None = None,
    ) -> None:
        self._repo = repository
        self._session = session
        self._stripe_client = stripe_client or StripeClient()
        self._refund_retry_delay_seconds = refund_retry_delay_seconds
        self._refund_retry_max_delay_seconds = refund_retry_max_delay_seconds
        self._refund_retry_window_seconds = refund_retry_window_seconds
        self._stripe_idempotency_window_seconds = stripe_idempotency_window_seconds
        self._jitter_fn = jitter_fn or random.uniform

    def _get_refund_policy(self) -> tuple[float, float, int, int]:
        if (
            self._refund_retry_delay_seconds is not None
            and self._refund_retry_max_delay_seconds is not None
            and self._refund_retry_window_seconds is not None
            and self._stripe_idempotency_window_seconds is not None
        ):
            return (
                self._refund_retry_delay_seconds,
                self._refund_retry_max_delay_seconds,
                self._refund_retry_window_seconds,
                self._stripe_idempotency_window_seconds,
            )
        try:
            cfg = get_worker_settings()
        except Exception:  # noqa: BLE001
            cfg = settings
        base_delay = (
            self._refund_retry_delay_seconds
            if self._refund_retry_delay_seconds is not None
            else float(getattr(cfg, "refund_retry_delay_seconds", 5.0))
        )
        max_delay = (
            self._refund_retry_max_delay_seconds
            if self._refund_retry_max_delay_seconds is not None
            else float(
                getattr(
                    cfg,
                    "refund_retry_max_delay_seconds",
                    DEFAULT_REFUND_RETRY_MAX_DELAY_SECONDS,
                )
            )
        )
        retry_window = (
            self._refund_retry_window_seconds
            if self._refund_retry_window_seconds is not None
            else int(
                getattr(
                    cfg,
                    "refund_retry_window_seconds",
                    MIN_REFUND_RETRY_WINDOW_SECONDS,
                )
            )
        )
        idempotency_window = (
            self._stripe_idempotency_window_seconds
            if self._stripe_idempotency_window_seconds is not None
            else int(
                getattr(
                    cfg,
                    "stripe_idempotency_window_seconds",
                    MAX_SAFE_STRIPE_IDEMPOTENCY_WINDOW_SECONDS,
                )
            )
        )
        return base_delay, max_delay, retry_window, idempotency_window

    def _compute_refund_backoff_seconds(self, attempt: int) -> float:
        """Растущая задержка с ограничением до 1 часа и случайным разбросом (jitter)."""
        base_delay, max_delay, _, _ = self._get_refund_policy()
        exp = min(max(0, attempt - 1), 20)
        raw = min(max_delay, base_delay * (2**exp))
        jitter = float(self._jitter_fn(0.75, 1.0))
        jitter = min(1.0, max(0.5, jitter))
        return min(max_delay, max(0.05, raw * jitter))

    def _enqueue_outbox_event(
        self,
        *,
        attempt: PaymentAttempt,
        session_record: StripeCheckoutSession | None,
        event_type: str,
        stripe_event_id: str | None = None,
        occurred_at: datetime.datetime | None = None,
    ) -> None:
        now = occurred_at or datetime.datetime.now(datetime.UTC)
        payload = {
            "order_id": attempt.order_id,
            "payment_attempt_id": attempt.id,
            "attempt_key": attempt.attempt_key,
            "stripe_session_id": (
                session_record.stripe_session_id if session_record else None
            ),
            "stripe_event_id": stripe_event_id,
            "amount_minor": attempt.amount_minor,
            "currency": attempt.currency.upper(),
            "mode": attempt.mode,
        }
        self._repo.record_outbox_event_idempotent(
            event_id=str(uuid.uuid4()),
            payment_attempt_id=attempt.id,
            order_id=attempt.order_id,
            event_type=event_type,
            payload=payload,
            occurred_at=now,
        )

    def _enqueue_order_closure_outbox_event(
        self,
        *,
        order_id: int,
        event_type: str,
        reason: str,
        occurred_at: datetime.datetime | None = None,
    ) -> None:
        now = occurred_at or datetime.datetime.now(datetime.UTC)
        payload = {
            "order_id": order_id,
            "payment_attempt_id": None,
            "attempt_key": None,
            "stripe_session_id": None,
            "stripe_event_id": None,
            "closure_reason": reason,
        }
        self._repo.record_outbox_event_idempotent(
            event_id=str(uuid.uuid4()),
            payment_attempt_id=None,
            order_id=order_id,
            event_type=event_type,
            payload=payload,
            occurred_at=now,
        )

    def _record_discrepancy(
        self,
        *,
        source: Literal["webhook", "reconcile", "cancel_conflict", "checkout"],
        reason: str,
        order_id: int | None = None,
        payment_attempt_id: int | None = None,
        stripe_session_id: str | None = None,
        stripe_event_id: str | None = None,
        expected_amount_minor: int | None = None,
        actual_amount_minor: int | None = None,
        expected_currency: str | None = None,
        actual_currency: str | None = None,
        details: dict[str, Any] | None = None,
    ) -> None:
        logger.warning(
            "Payment validation discrepancy source=%s reason=%s order_id=%s payment_attempt_id=%s",
            source,
            reason,
            order_id,
            payment_attempt_id,
        )
        self._repo.record_discrepancy(
            PaymentDiscrepancy(
                order_id=order_id,
                payment_attempt_id=payment_attempt_id,
                stripe_session_id=stripe_session_id,
                stripe_event_id=stripe_event_id,
                source=source,
                reason=reason,
                expected_amount_minor=expected_amount_minor,
                actual_amount_minor=actual_amount_minor,
                expected_currency=expected_currency,
                actual_currency=actual_currency,
                details=details or {},
            )
        )

    def _validate_and_record_paid_discrepancy(
        self,
        *,
        source: Literal["webhook", "reconcile", "cancel_conflict"],
        attempt: PaymentAttempt,
        session_rec: StripeCheckoutSession,
        session_obj: Any,
        stripe_event_id: str | None = None,
        event_livemode: bool | None = None,
    ) -> str | None:
        """Единна проверка на потвърдено Stripe плащане (режим, чужда сесия, сума, валута)."""
        expected_livemode = settings.stripe_mode == "live"
        retrieved_sid = _read_session_field(session_obj, "id", None)
        session_livemode = _read_session_field(session_obj, "livemode", None)
        raw_amount = _read_session_field(session_obj, "amount_total", None)
        actual_amount = (
            raw_amount
            if isinstance(raw_amount, int) and not isinstance(raw_amount, bool)
            else None
        )
        raw_currency = _read_session_field(session_obj, "currency", None)
        actual_currency = (
            str(raw_currency).upper() if raw_currency is not None else None
        )

        mismatch_reason: str | None = None
        if (
            event_livemode is not None and bool(event_livemode) != expected_livemode
        ) or (
            session_livemode is not None and bool(session_livemode) != expected_livemode
        ):
            mismatch_reason = "mode_mismatch"
        elif (
            attempt.mode != settings.stripe_mode
            or session_rec.mode != settings.stripe_mode
        ):
            mismatch_reason = "attempt_mode_mismatch"
        elif (
            retrieved_sid is not None
            and session_rec.stripe_session_id is not None
            and str(retrieved_sid) != session_rec.stripe_session_id
        ):
            mismatch_reason = "session_id_mismatch"
        else:
            client_ref = _read_session_field(session_obj, "client_reference_id", None)
            if (
                client_ref is not None
                and _parse_optional_int(client_ref) != attempt.order_id
            ):
                mismatch_reason = "session_order_mismatch"
            else:
                metadata = _read_session_field(session_obj, "metadata", None)
                meta_oid = (
                    _read_session_field(metadata, "order_id", None)
                    if metadata is not None
                    else None
                )
                meta_ak = (
                    _read_session_field(metadata, "attempt_key", None)
                    if metadata is not None
                    else None
                )
                meta_paid = (
                    _read_session_field(metadata, "payment_attempt_id", None)
                    if metadata is not None
                    else None
                )
                if (
                    meta_oid is not None
                    and _parse_optional_int(meta_oid) != attempt.order_id
                ):
                    mismatch_reason = "session_order_mismatch"
                elif meta_ak is not None and str(meta_ak) != attempt.attempt_key:
                    mismatch_reason = "session_attempt_key_mismatch"
                elif (
                    meta_paid is not None
                    and _parse_optional_int(meta_paid) != attempt.id
                ):
                    mismatch_reason = "session_attempt_id_mismatch"

        if mismatch_reason is None and (
            actual_amount is None
            or actual_amount != attempt.amount_minor
            or actual_amount != session_rec.amount_minor
        ):
            mismatch_reason = "amount_mismatch"

        if mismatch_reason is None and (
            not actual_currency
            or actual_currency != attempt.currency.upper()
            or actual_currency != session_rec.currency.upper()
        ):
            mismatch_reason = "currency_mismatch"

        if mismatch_reason is not None:
            self._record_discrepancy(
                source=source,
                reason=mismatch_reason,
                order_id=attempt.order_id,
                payment_attempt_id=attempt.id,
                stripe_session_id=str(retrieved_sid)
                if retrieved_sid is not None
                else session_rec.stripe_session_id,
                stripe_event_id=stripe_event_id,
                expected_amount_minor=attempt.amount_minor,
                actual_amount_minor=actual_amount,
                expected_currency=attempt.currency.upper(),
                actual_currency=actual_currency,
                details={
                    "expected_mode": settings.stripe_mode,
                    "session_livemode": session_livemode,
                    "expected_stripe_session_id": session_rec.stripe_session_id,
                },
            )
            return mismatch_reason
        return None

    def _complete_verified_payment(
        self,
        *,
        attempt: PaymentAttempt,
        session_rec: StripeCheckoutSession,
        retrieved_sid: str | None = None,
        stripe_event_id: str | None = None,
        payment_intent_id: str | None = None,
    ) -> None:
        if session_rec.stripe_session_id is None and retrieved_sid:
            session_rec.stripe_session_id = retrieved_sid
        if payment_intent_id and not session_rec.stripe_payment_intent_id:
            session_rec.stripe_payment_intent_id = str(payment_intent_id)
        attempt.status = "succeeded"
        session_rec.status = "completed"
        self._repo.clear_transient_order_closure(attempt.order_id)
        self._enqueue_outbox_event(
            attempt=attempt,
            session_record=session_rec,
            event_type="payment.succeeded",
            stripe_event_id=stripe_event_id,
        )

    @staticmethod
    def _build_stripe_checkout_params(
        *,
        order_id: int,
        attempt_id: int,
        session_db_id: int,
        attempt_key: str,
        idempotency_key: str,
        line_items: list[dict[str, Any]],
    ) -> dict[str, Any]:
        return {
            "line_items": line_items,
            "success_url": settings.stripe_success_url.format(order_id=order_id),
            "cancel_url": settings.stripe_cancel_url.format(order_id=order_id),
            "metadata": {
                "order_id": str(order_id),
                "attempt_id": str(session_db_id),
                "payment_attempt_id": str(attempt_id),
                "attempt_key": attempt_key,
            },
            "client_reference_id": str(order_id),
            "idempotency_key": idempotency_key,
        }

    def _ensure_initiated_within_safe_window(
        self,
        *,
        attempt: PaymentAttempt,
        source: Literal["reconcile", "checkout"],
        current_time: datetime.datetime,
    ) -> bool:
        """Единна проверка на безопасния срок за повтор на Stripe create_checkout_session."""
        created_utc = _ensure_utc(attempt.created_at)
        curr_utc = _ensure_utc(current_time)
        if (curr_utc - created_utc) <= datetime.timedelta(
            seconds=settings.stripe_idempotency_window_seconds
        ):
            return True

        if not self._repo.has_discrepancy(
            payment_attempt_id=attempt.id,
            reason="idempotency_window_expired",
        ):
            self._record_discrepancy(
                source=source,
                reason="idempotency_window_expired",
                order_id=attempt.order_id,
                payment_attempt_id=attempt.id,
                expected_amount_minor=attempt.amount_minor,
                expected_currency=attempt.currency.upper(),
                details={
                    "attempt_key": attempt.attempt_key,
                    "attempt_created_at": created_utc.isoformat(),
                    "order_expires_at": (
                        _ensure_utc(attempt.order_expires_at).isoformat()
                        if attempt.order_expires_at is not None
                        else None
                    ),
                    "window_seconds": settings.stripe_idempotency_window_seconds,
                },
            )
        return False

    def _record_ignored_stripe_event(
        self,
        *,
        event_id: str,
        event_type: str,
        order_id: int | None = None,
        payment_attempt_id: int | None = None,
        response_status: str,
        reason: str | None = None,
    ) -> dict[str, Any]:
        try:
            self._repo.record_stripe_event(
                StripeProcessedEvent(
                    stripe_event_id=event_id,
                    event_type=event_type,
                    order_id=order_id,
                    payment_attempt_id=payment_attempt_id,
                )
            )
            self._session.commit()
        except IntegrityError:
            self._session.rollback()
            if self._repo.is_stripe_event_processed(event_id):
                return {"status": "already_processed", "event_id": event_id}
            raise
        result: dict[str, Any] = {"status": response_status, "event_id": event_id}
        if reason is not None:
            result["reason"] = reason
        return result

    def create_checkout_session(
        self,
        req: InternalCheckoutSessionRequest,
    ) -> InternalCheckoutSessionResponse:
        """Създава или безопасно връща активна Stripe Checkout сесия без DB заключване при мрежовия I/O."""
        if req.amount_minor < 50:
            raise InvalidPaymentAmount(
                "Order total must be at least 50 cents (EUR 0.50) for Stripe Checkout"
            )
        if req.amount_minor > 99_999_999:
            raise InvalidPaymentAmount(
                "Order total exceeds Stripe's maximum allowed amount"
            )

        # Фаза 1: Синхронизация по order_id и запис в 'initiated' преди заявка към Stripe
        try:
            self._repo.acquire_order_lock(req.order_id)

            if (
                self._repo.get_succeeded_attempt_by_order_for_update(req.order_id)
                is not None
            ):
                raise OrderAlreadyPaid("Order is already paid")

            closure = self._repo.get_order_closure_for_update(req.order_id)
            if closure is not None:
                self._session.commit()
                raise PaymentStateConflict(
                    current_status=closure.status,
                    message=f"Cannot create checkout session for order in status '{closure.status}'",
                )

            same_key_attempt = self._repo.get_attempt_by_order_and_key_for_update(
                req.order_id, req.attempt_key
            )
            if same_key_attempt is not None and same_key_attempt.status in (
                "failed",
                "expired",
                "declined",
            ):
                raise AttemptTerminalError(
                    f"Payment attempt key '{req.attempt_key}' already ended with status '{same_key_attempt.status}'"
                )

            active_attempt = self._repo.get_active_attempt_by_order_for_update(
                req.order_id
            )
            session_record: StripeCheckoutSession | None = None

            if active_attempt is not None:
                if req.order_expires_at is not None:
                    active_attempt.order_expires_at = req.order_expires_at
                session_record = self._repo.get_stripe_session_by_attempt_id_for_update(
                    active_attempt.id
                )

                if active_attempt.status in ("cancelling", "processing"):
                    self._session.commit()
                    raise PaymentStateConflict(
                        current_status=active_attempt.status,
                        message=f"Cannot create checkout session while payment is in status '{active_attempt.status}'",
                    )

                if (
                    active_attempt.status == "open"
                    and session_record is not None
                    and session_record.stripe_session_id
                    and session_record.checkout_url
                ):
                    result = InternalCheckoutSessionResponse(
                        payment_attempt_id=active_attempt.id,
                        session_id=session_record.stripe_session_id,
                        checkout_url=session_record.checkout_url,
                        status=session_record.status,
                    )
                    self._session.commit()
                    return result

                if active_attempt.status == "initiated":
                    if active_attempt.attempt_key != req.attempt_key:
                        self._session.commit()
                        raise PaymentStateConflict(
                            current_status="initiated",
                            message="Another checkout session initiation is already in progress",
                        )
                    attempt = active_attempt
                    if session_record is None:
                        session_record = StripeCheckoutSession(
                            payment_attempt_id=attempt.id,
                            order_id=req.order_id,
                            status="initiated",
                            amount_minor=attempt.amount_minor,
                            currency=attempt.currency,
                            mode=attempt.mode,
                            idempotency_key=attempt.attempt_key,
                        )
                        self._repo.add_stripe_session(session_record)
                        self._session.flush()
                    if (
                        not session_record.stripe_session_id
                        and not self._ensure_initiated_within_safe_window(
                            attempt=attempt,
                            source="checkout",
                            current_time=datetime.datetime.now(datetime.UTC),
                        )
                    ):
                        self._session.commit()
                        raise PaymentStateConflict(
                            current_status="discrepancy",
                            message="Payment initiation exceeded safe Stripe idempotency window; manual review required",
                        )
                else:
                    raise PaymentStateConflict(
                        current_status=active_attempt.status,
                        message=f"Unsupported active attempt status '{active_attempt.status}'",
                    )
            else:
                serialized_items = [
                    {
                        "price_data": {
                            "currency": item.currency.lower(),
                            "unit_amount": item.unit_amount,
                            "product_data": {"name": item.name},
                        },
                        "quantity": item.quantity,
                    }
                    for item in req.line_items
                ]
                attempt = PaymentAttempt(
                    order_id=req.order_id,
                    attempt_key=req.attempt_key,
                    payment_method="stripe_checkout",
                    status="initiated",
                    amount_minor=req.amount_minor,
                    currency=req.currency,
                    mode=settings.stripe_mode,
                    line_items=serialized_items,
                    order_expires_at=req.order_expires_at,
                )
                self._repo.add_attempt(attempt)
                self._session.flush()

                session_record = StripeCheckoutSession(
                    payment_attempt_id=attempt.id,
                    order_id=req.order_id,
                    status="initiated",
                    amount_minor=req.amount_minor,
                    currency=req.currency,
                    mode=settings.stripe_mode,
                    idempotency_key=req.attempt_key,
                )
                self._repo.add_stripe_session(session_record)
                self._session.flush()

            attempt_id = attempt.id
            session_db_id = session_record.id
            checkout_params = self._build_stripe_checkout_params(
                order_id=req.order_id,
                attempt_id=attempt_id,
                session_db_id=session_db_id,
                attempt_key=attempt.attempt_key,
                idempotency_key=session_record.idempotency_key,
                line_items=list(attempt.line_items),
            )
            self._session.commit()
        except Exception:
            self._session.rollback()
            raise

        # Фаза 2: Мрежова заявка към Stripe БЕЗ отворена транзакция и БЕЗ DB заключване
        try:
            stripe_session = self._stripe_client.create_checkout_session(
                **checkout_params
            )
        except StripeNotConfigured:
            raise
        except Exception as exc:
            # Оставяме 'initiated' със стабилния idempotency_key -> повторен опит извлича същата сесия
            raise StripeServiceError(
                f"Stripe session creation failed: {type(exc).__name__}"
            ) from exc

        # Фаза 3: Запис на резултата от Stripe под кратко заключване
        try:
            self._repo.acquire_order_lock(req.order_id)
            attempt_rec = self._repo.get_attempt_by_id_for_update(attempt_id)
            session_rec = self._repo.get_stripe_session_by_id_for_update(session_db_id)

            if attempt_rec is not None and session_rec is not None:
                if session_rec.stripe_session_id is None:
                    session_rec.stripe_session_id = stripe_session.id
                if session_rec.checkout_url is None:
                    session_rec.checkout_url = stripe_session.url

                if (
                    attempt_rec.status == "succeeded"
                    or session_rec.status == "completed"
                ):
                    session_rec.status = "completed"
                    self._session.commit()
                    return InternalCheckoutSessionResponse(
                        payment_attempt_id=attempt_rec.id,
                        session_id=session_rec.stripe_session_id or stripe_session.id,
                        checkout_url=session_rec.checkout_url or stripe_session.url,
                        status="completed",
                    )

                closure_after = self._repo.get_order_closure_for_update(req.order_id)
                if (
                    closure_after is not None
                    or attempt_rec.status in ("cancelling", "expired")
                    or session_rec.status in ("cancelling", "expired")
                ):
                    attempt_rec.status = "cancelling"
                    session_rec.status = "cancelling"
                    self._session.commit()

                    try:
                        self._stripe_client.expire_checkout_session(stripe_session.id)
                    except Exception as exc:
                        if "already expired" not in str(exc).lower():
                            raise StripeServiceError(
                                f"Failed to expire late session in Stripe: {type(exc).__name__}"
                            ) from exc

                    self._repo.acquire_order_lock(req.order_id)
                    attempt_rec = self._repo.get_attempt_by_id_for_update(attempt_id)
                    session_rec = self._repo.get_stripe_session_by_id_for_update(
                        session_db_id
                    )
                    if attempt_rec is not None:
                        attempt_rec.status = "expired"
                    if session_rec is not None:
                        session_rec.status = "expired"
                    self._session.commit()
                    conflict_status = (
                        closure_after.status
                        if closure_after is not None
                        else "cancelled"
                    )
                    raise PaymentStateConflict(
                        current_status=conflict_status,
                        message="Order was cancelled while creating checkout session",
                    )

                if attempt_rec.status == "initiated":
                    attempt_rec.status = "open"
                    session_rec.status = "open"
                    self._session.commit()
                    return InternalCheckoutSessionResponse(
                        payment_attempt_id=attempt_rec.id,
                        session_id=stripe_session.id,
                        checkout_url=stripe_session.url,
                        status="open",
                    )

            self._session.commit()
            return InternalCheckoutSessionResponse(
                payment_attempt_id=attempt_id,
                session_id=stripe_session.id,
                checkout_url=stripe_session.url,
                status="open",
            )
        except Exception:
            self._session.rollback()
            raise

    def cancel_or_expire_order(
        self,
        order_id: int,
        req: InternalCancelPaymentRequest,
    ) -> InternalCancelPaymentResponse:
        """Проверява и прекратява активна Stripe сесия при отказ от поръчка или изтичане на резерва."""
        closure_status = "cancelled" if req.reason == "cancel" else "expired"
        transient_status = "cancelling" if req.reason == "cancel" else "expiring"
        try:
            self._repo.acquire_order_lock(order_id)

            if (
                self._repo.get_succeeded_attempt_by_order_for_update(order_id)
                is not None
            ):
                self._session.commit()
                raise OrderAlreadyPaid("Cannot cancel paid order")

            existing_closure = self._repo.get_order_closure_for_update(order_id)
            if existing_closure is not None:
                return self._handle_existing_order_closure(
                    order_id=order_id,
                    existing_closure=existing_closure,
                    requested_closure_status=closure_status,
                )

            active_attempt = self._repo.get_active_attempt_by_order_for_update(order_id)
            if active_attempt is None:
                latest_attempt = self._repo.get_latest_attempt_by_order_for_update(
                    order_id
                )
                latest_session = (
                    self._repo.get_stripe_session_by_attempt_id_for_update(
                        latest_attempt.id
                    )
                    if latest_attempt is not None
                    else None
                )
                self._finalize_order_closure_with_outbox(
                    order_id=order_id,
                    final_closure_status=closure_status,
                    reason=req.reason,
                    attempt=latest_attempt,
                    session_rec=latest_session,
                    mark_attempt_expired=False,
                    emit_expired_event=(
                        latest_attempt is not None
                        and latest_attempt.status == "expired"
                    ),
                )
                self._session.commit()
                return InternalCancelPaymentResponse(status="can_cancel", action="none")

            if req.order_expires_at is not None:
                active_attempt.order_expires_at = req.order_expires_at

            if active_attempt.status == "processing":
                self._session.commit()
                raise PaymentStateConflict(
                    current_status="processing",
                    message="Cannot cancel order while payment is processing",
                )

            session_rec = self._repo.get_stripe_session_by_attempt_id_for_update(
                active_attempt.id
            )
            stripe_session_id = (
                session_rec.stripe_session_id if session_rec is not None else None
            )

            # Изходът от загубен отговор при initiated (без stripe_session_id) не може да се докаже локално:
            # пазим резерва както при ръчна отмяна, така и при изтичане на срока.
            if active_attempt.status == "initiated" and not stripe_session_id:
                self._session.commit()
                raise PaymentStateConflict(
                    current_status="initiated",
                    message="Payment session creation outcome is unknown; reserve must be preserved.",
                )

            if not stripe_session_id:
                self._finalize_order_closure_with_outbox(
                    order_id=order_id,
                    final_closure_status=closure_status,
                    reason=req.reason,
                    attempt=active_attempt,
                    session_rec=session_rec,
                    mark_attempt_expired=True,
                    emit_expired_event=True,
                )
                self._session.commit()
                return InternalCancelPaymentResponse(
                    status="can_cancel", action="no_stripe_session"
                )

            attempt_id = active_attempt.id
            session_db_id = session_rec.id  # type: ignore[union-attr]
            active_attempt.status = "cancelling"
            session_rec.status = "cancelling"  # type: ignore[union-attr]
            self._repo.upsert_transient_order_closure(
                order_id=order_id,
                status=transient_status,
                reason=req.reason,
            )
            self._session.commit()
        except Exception:
            self._session.rollback()
            raise

        # Фаза 2: Прекратяване в Stripe извън DB заключването
        try:
            self._stripe_client.expire_checkout_session(stripe_session_id)
        except StripeNotConfigured:
            self._revert_cancelling_to_open(order_id, attempt_id, session_db_id)
            raise
        except Exception as exc:
            err_msg = str(exc).lower()
            if "already expired" in err_msg:
                pass
            elif "complete" in err_msg or "already paid" in err_msg:
                # Плащането може да е успяло в същия момент: сверяваме директно със Stripe
                self._sync_after_expire_conflict(
                    order_id, attempt_id, session_db_id, stripe_session_id
                )
            else:
                self._revert_cancelling_to_open(order_id, attempt_id, session_db_id)
                raise StripeServiceError(
                    f"Failed to expire Stripe session: {type(exc).__name__}"
                ) from exc

        # Фаза 3: Заключване и окончателно маркиране expired (освен ако междувременно webhook не е платил)
        try:
            self._repo.acquire_order_lock(order_id)
            if (
                self._repo.get_succeeded_attempt_by_order_for_update(order_id)
                is not None
            ):
                self._repo.clear_transient_order_closure(order_id)
                self._session.commit()
                raise OrderAlreadyPaid(
                    "Payment completed before cancellation could finish"
                )

            attempt_rec = self._repo.get_attempt_by_id_for_update(attempt_id)
            session_rec = self._repo.get_stripe_session_by_id_for_update(session_db_id)

            if (attempt_rec is not None and attempt_rec.status == "succeeded") or (
                session_rec is not None and session_rec.status == "completed"
            ):
                self._repo.clear_transient_order_closure(order_id)
                self._session.commit()
                raise OrderAlreadyPaid(
                    "Payment completed before cancellation could finish"
                )

            other_active = self._repo.get_active_attempt_by_order_for_update(order_id)
            if other_active is not None and other_active.id != attempt_id:
                other_status = other_active.status
                self._repo.clear_transient_order_closure(order_id)
                self._session.commit()
                raise PaymentStateConflict(
                    current_status=other_status,
                    message=f"Cannot finalize cancellation while attempt is in status '{other_status}'",
                )

            closure_now = self._repo.get_order_closure_for_update(order_id)
            if closure_now is not None and closure_now.status in (
                "cancelled",
                "expired",
            ):
                return self._handle_existing_order_closure(
                    order_id=order_id,
                    existing_closure=closure_now,
                    requested_closure_status=closure_status,
                )

            self._finalize_order_closure_with_outbox(
                order_id=order_id,
                final_closure_status=closure_status,
                reason=req.reason,
                attempt=attempt_rec,
                session_rec=session_rec,
                mark_attempt_expired=True,
                emit_expired_event=True,
            )
            self._session.commit()
            return InternalCancelPaymentResponse(
                status="can_cancel",
                action="expired_in_stripe",
            )
        except Exception:
            self._session.rollback()
            raise

    def _handle_existing_order_closure(
        self,
        *,
        order_id: int,
        existing_closure: PaymentOrderClosure,
        requested_closure_status: str,
    ) -> InternalCancelPaymentResponse:
        """Зачита съществуващото затваряне като източник на истина без противоречащи промени или събития."""
        if existing_closure.status in ("cancelling", "expiring"):
            conflict_status = existing_closure.status
            self._session.commit()
            raise PaymentStateConflict(
                current_status=conflict_status,
                message=f"Order cancellation is already in status '{conflict_status}'",
            )

        if existing_closure.status != requested_closure_status:
            conflict_status = existing_closure.status
            self._session.commit()
            raise PaymentStateConflict(
                current_status=conflict_status,
                message=(
                    f"Order payment closure is already finalized with status "
                    f"'{conflict_status}'"
                ),
            )

        latest_attempt = self._repo.get_latest_attempt_by_order_for_update(order_id)
        latest_session = (
            self._repo.get_stripe_session_by_attempt_id_for_update(latest_attempt.id)
            if latest_attempt is not None
            else None
        )
        if existing_closure.status == "cancelled":
            if latest_attempt is not None:
                self._enqueue_outbox_event(
                    attempt=latest_attempt,
                    session_record=latest_session,
                    event_type="payment.cancelled",
                )
            else:
                self._enqueue_order_closure_outbox_event(
                    order_id=order_id,
                    event_type="payment.cancelled",
                    reason=existing_closure.reason,
                )
            self._session.commit()
            return InternalCancelPaymentResponse(
                status="can_cancel", action="already_cancelled"
            )

        if latest_attempt is not None and latest_attempt.status == "expired":
            self._enqueue_outbox_event(
                attempt=latest_attempt,
                session_record=latest_session,
                event_type="payment.expired",
            )
        self._session.commit()
        return InternalCancelPaymentResponse(
            status="already_expired", action="already_expired"
        )

    def _finalize_order_closure_with_outbox(
        self,
        *,
        order_id: int,
        final_closure_status: str,
        reason: str,
        attempt: PaymentAttempt | None,
        session_rec: StripeCheckoutSession | None,
        mark_attempt_expired: bool,
        emit_expired_event: bool,
    ) -> None:
        """Финализира поръчковото закрытие и в същата транзакция записва outbox събитие при нужда."""
        if attempt is not None:
            was_active_or_cancelling = attempt.status in (
                "initiated",
                "open",
                "cancelling",
                "processing",
            )
            if mark_attempt_expired and was_active_or_cancelling:
                attempt.status = "expired"
                if session_rec is not None and session_rec.status not in (
                    "completed",
                    "failed",
                    "expired",
                ):
                    session_rec.status = "expired"
            if final_closure_status == "cancelled":
                self._enqueue_outbox_event(
                    attempt=attempt,
                    session_record=session_rec,
                    event_type="payment.cancelled",
                )
            elif emit_expired_event and (
                was_active_or_cancelling or attempt.status == "expired"
            ):
                self._enqueue_outbox_event(
                    attempt=attempt,
                    session_record=session_rec,
                    event_type="payment.expired",
                )
        elif final_closure_status == "cancelled":
            self._enqueue_order_closure_outbox_event(
                order_id=order_id,
                event_type="payment.cancelled",
                reason=reason,
            )
        self._repo.finalize_order_closure(
            order_id=order_id,
            status=final_closure_status,
            reason=reason,
        )

    def _revert_cancelling_to_open(
        self, order_id: int, attempt_id: int, session_db_id: int
    ) -> None:
        try:
            self._repo.acquire_order_lock(order_id)
            attempt_rec = self._repo.get_attempt_by_id_for_update(attempt_id)
            session_rec = self._repo.get_stripe_session_by_id_for_update(session_db_id)
            if attempt_rec is not None and attempt_rec.status == "cancelling":
                attempt_rec.status = "open"
            if session_rec is not None and session_rec.status == "cancelling":
                session_rec.status = "open"
            self._repo.clear_transient_order_closure(order_id)
            self._session.commit()
        except Exception:  # noqa: BLE001
            self._session.rollback()

    def _sync_after_expire_conflict(
        self,
        order_id: int,
        attempt_id: int,
        session_db_id: int,
        stripe_session_id: str,
    ) -> None:
        try:
            stripe_session = self._stripe_client.retrieve_checkout_session(
                stripe_session_id
            )
        except Exception as exc:
            self._revert_cancelling_to_open(order_id, attempt_id, session_db_id)
            raise StripeServiceError(
                f"Failed to verify Stripe session after expire conflict: {type(exc).__name__}"
            ) from exc

        payment_status = _read_session_field(stripe_session, "payment_status", None)
        stripe_state = _read_session_field(stripe_session, "status", None)

        if payment_status == "paid":
            self._repo.acquire_order_lock(order_id)
            attempt_rec = self._repo.get_attempt_by_id_for_update(attempt_id)
            session_rec = self._repo.get_stripe_session_by_id_for_update(session_db_id)
            if (
                self._repo.get_succeeded_attempt_by_order_for_update(order_id)
                is not None
            ) or (attempt_rec is not None and attempt_rec.status == "succeeded"):
                self._repo.clear_transient_order_closure(order_id)
                self._session.commit()
                raise OrderAlreadyPaid(
                    "Payment completed before cancellation could finish"
                )

            if attempt_rec is None or session_rec is None:
                self._record_discrepancy(
                    source="cancel_conflict",
                    reason="invalid_attempt",
                    order_id=order_id,
                    payment_attempt_id=attempt_id,
                    stripe_session_id=stripe_session_id,
                )
                self._repo.clear_transient_order_closure(order_id)
                self._session.commit()
                raise PaymentStateConflict(
                    current_status="discrepancy",
                    message="Payment attempt not found during cancel conflict verification",
                )

            mismatch_reason = self._validate_and_record_paid_discrepancy(
                source="cancel_conflict",
                attempt=attempt_rec,
                session_rec=session_rec,
                session_obj=stripe_session,
            )
            if mismatch_reason is not None:
                if attempt_rec.status == "cancelling":
                    attempt_rec.status = "open"
                if session_rec.status == "cancelling":
                    session_rec.status = "open"
                self._repo.clear_transient_order_closure(order_id)
                self._session.commit()
                raise PaymentStateConflict(
                    current_status="discrepancy",
                    message=f"Stripe payment validation discrepancy ({mismatch_reason}); order remains reserved",
                )

            self._complete_verified_payment(
                attempt=attempt_rec,
                session_rec=session_rec,
                retrieved_sid=stripe_session_id,
                payment_intent_id=_read_session_field(
                    stripe_session, "payment_intent", None
                ),
            )
            self._session.commit()
            raise OrderAlreadyPaid("Payment completed before cancellation could finish")

        if stripe_state == "complete":
            self._repo.acquire_order_lock(order_id)
            attempt_rec = self._repo.get_attempt_by_id_for_update(attempt_id)
            session_rec = self._repo.get_stripe_session_by_id_for_update(session_db_id)
            if (
                (
                    self._repo.get_succeeded_attempt_by_order_for_update(order_id)
                    is not None
                )
                or (attempt_rec is not None and attempt_rec.status == "succeeded")
                or (session_rec is not None and session_rec.status == "completed")
            ):
                self._repo.clear_transient_order_closure(order_id)
                self._session.commit()
                raise OrderAlreadyPaid(
                    "Payment completed before cancellation could finish"
                )

            if attempt_rec is not None and attempt_rec.status in (
                "failed",
                "expired",
                "declined",
            ):
                self._session.commit()
                return

            if attempt_rec is not None and attempt_rec.status in (
                "initiated",
                "open",
                "cancelling",
                "processing",
            ):
                was_processing = attempt_rec.status == "processing"
                attempt_rec.status = "processing"
                if session_rec is not None:
                    session_rec.status = "processing"
                if not was_processing:
                    self._enqueue_outbox_event(
                        attempt=attempt_rec,
                        session_record=session_rec,
                        event_type="payment.processing",
                    )
            self._repo.clear_transient_order_closure(order_id)
            self._session.commit()
            raise PaymentStateConflict(
                current_status="processing",
                message="Cannot cancel order while payment is processing",
            )

        if stripe_state == "open":
            self._revert_cancelling_to_open(order_id, attempt_id, session_db_id)
            raise StripeServiceError(
                "Stripe session remained open after expire conflict"
            )

    def process_stripe_webhook(
        self, payload: bytes, sig_header: str | None
    ) -> dict[str, Any]:
        """Обработва Stripe webhook с проверка на суров подпис, livemode и запис в Outbox."""
        event_raw = self._stripe_client.construct_webhook_event(payload, sig_header)
        event: dict[str, Any] = (
            event_raw.to_dict() if hasattr(event_raw, "to_dict") else dict(event_raw)
        )
        event_id = event["id"]
        event_type = event["type"]

        if self._repo.is_stripe_event_processed(event_id):
            return {"status": "already_processed", "event_id": event_id}

        expected_livemode = settings.stripe_mode == "live"
        if event.get("livemode") != expected_livemode:
            self._record_discrepancy(
                source="webhook",
                reason="mode_mismatch",
                stripe_event_id=event_id,
                details={
                    "expected_livemode": expected_livemode,
                    "event_livemode": event.get("livemode"),
                },
            )
            return self._record_ignored_stripe_event(
                event_id=event_id,
                event_type=event_type,
                response_status="ignored",
                reason="mode_mismatch",
            )

        supported_events = {
            "checkout.session.completed",
            "checkout.session.async_payment_succeeded",
            "checkout.session.async_payment_failed",
            "checkout.session.expired",
            "refund.created",
            "refund.updated",
            "refund.failed",
            "charge.refunded",
        }
        if event_type not in supported_events:
            return self._record_ignored_stripe_event(
                event_id=event_id,
                event_type=event_type,
                response_status="ignored",
            )

        if event_type in (
            "refund.created",
            "refund.updated",
            "refund.failed",
            "charge.refunded",
        ):
            raw_refund_obj = event.get("data", {}).get("object", {})
            refund_data: dict[str, Any] = (
                raw_refund_obj.to_dict()
                if hasattr(raw_refund_obj, "to_dict")
                else dict(raw_refund_obj)
            )
            return self._process_refund_webhook(
                event_id=event_id,
                event_type=event_type,
                obj_data=refund_data,
            )

        raw_obj = event.get("data", {}).get("object", {})
        session_data: dict[str, Any] = (
            raw_obj.to_dict() if hasattr(raw_obj, "to_dict") else dict(raw_obj)
        )
        if "livemode" in session_data and session_data["livemode"] != expected_livemode:
            self._record_discrepancy(
                source="webhook",
                reason="mode_mismatch",
                stripe_session_id=session_data.get("id"),
                stripe_event_id=event_id,
                details={
                    "expected_livemode": expected_livemode,
                    "session_livemode": session_data.get("livemode"),
                },
            )
            return self._record_ignored_stripe_event(
                event_id=event_id,
                event_type=event_type,
                response_status="ignored",
                reason="mode_mismatch",
            )

        stripe_session_id = session_data.get("id")
        metadata = session_data.get("metadata") or {}
        order_id_raw = metadata.get("order_id") or session_data.get(
            "client_reference_id"
        )
        attempt_id_raw = metadata.get("attempt_id")
        payment_attempt_id_raw = metadata.get("payment_attempt_id")

        order_id = _parse_optional_int(order_id_raw)
        session_db_id = _parse_optional_int(attempt_id_raw)
        payment_attempt_id = _parse_optional_int(payment_attempt_id_raw)

        if order_id is None and stripe_session_id:
            found = self._repo.get_stripe_session_by_stripe_id(stripe_session_id)
            if found is not None:
                order_id = found.order_id
                if session_db_id is None:
                    session_db_id = found.id
                if payment_attempt_id is None:
                    payment_attempt_id = found.payment_attempt_id

        if order_id is None or not stripe_session_id:
            return self._record_ignored_stripe_event(
                event_id=event_id,
                event_type=event_type,
                response_status="ignored",
                reason="missing_identifiers",
            )

        try:
            self._repo.acquire_order_lock(order_id)

            if self._repo.is_stripe_event_processed(event_id):
                self._session.commit()
                return {"status": "already_processed", "event_id": event_id}

            session_rec = self._resolve_session_for_webhook(
                order_id=order_id,
                session_db_id=session_db_id,
                payment_attempt_id=payment_attempt_id,
                stripe_session_id=stripe_session_id,
            )
            if session_rec is None or session_rec.order_id != order_id:
                self._record_discrepancy(
                    source="webhook",
                    reason="invalid_attempt",
                    order_id=order_id,
                    stripe_session_id=stripe_session_id,
                    stripe_event_id=event_id,
                )
                return self._record_ignored_stripe_event(
                    event_id=event_id,
                    event_type=event_type,
                    order_id=order_id,
                    response_status="mismatched",
                    reason="invalid_attempt",
                )

            attempt = self._repo.get_attempt_by_id_for_update(
                session_rec.payment_attempt_id
            )
            if attempt is None:
                self._record_discrepancy(
                    source="webhook",
                    reason="invalid_attempt",
                    order_id=order_id,
                    stripe_session_id=stripe_session_id,
                    stripe_event_id=event_id,
                )
                return self._record_ignored_stripe_event(
                    event_id=event_id,
                    event_type=event_type,
                    order_id=order_id,
                    response_status="mismatched",
                    reason="invalid_attempt",
                )

            if (
                session_rec.stripe_session_id is not None
                and session_rec.stripe_session_id != stripe_session_id
            ):
                self._record_discrepancy(
                    source="webhook",
                    reason="session_id_mismatch",
                    order_id=order_id,
                    payment_attempt_id=attempt.id,
                    stripe_session_id=stripe_session_id,
                    stripe_event_id=event_id,
                    details={
                        "expected_stripe_session_id": session_rec.stripe_session_id
                    },
                )
                return self._record_ignored_stripe_event(
                    event_id=event_id,
                    event_type=event_type,
                    order_id=order_id,
                    payment_attempt_id=attempt.id,
                    response_status="mismatched",
                    reason="session_id_mismatch",
                )

            if session_rec.mode != settings.stripe_mode:
                self._record_discrepancy(
                    source="webhook",
                    reason="attempt_mode_mismatch",
                    order_id=order_id,
                    payment_attempt_id=attempt.id,
                    stripe_session_id=stripe_session_id,
                    stripe_event_id=event_id,
                    details={
                        "expected_mode": settings.stripe_mode,
                        "attempt_mode": session_rec.mode,
                    },
                )
                return self._record_ignored_stripe_event(
                    event_id=event_id,
                    event_type=event_type,
                    order_id=order_id,
                    payment_attempt_id=attempt.id,
                    response_status="mismatched",
                    reason="attempt_mode_mismatch",
                )

            if event_type in (
                "checkout.session.completed",
                "checkout.session.async_payment_succeeded",
            ):
                if event_type == "checkout.session.completed":
                    payment_status = session_data.get("payment_status")
                    if payment_status != "paid":
                        if session_rec.stripe_session_id is None and stripe_session_id:
                            session_rec.stripe_session_id = stripe_session_id
                        if attempt.status in ("initiated", "open"):
                            attempt.status = "processing"
                            session_rec.status = "processing"
                            self._enqueue_outbox_event(
                                attempt=attempt,
                                session_record=session_rec,
                                event_type="payment.processing",
                                stripe_event_id=event_id,
                            )
                            return self._commit_processed_event(
                                event_id=event_id,
                                event_type=event_type,
                                order_id=order_id,
                                payment_attempt_id=attempt.id,
                                response_status="processing",
                            )
                        if attempt.status == "processing":
                            return self._commit_processed_event(
                                event_id=event_id,
                                event_type=event_type,
                                order_id=order_id,
                                payment_attempt_id=attempt.id,
                                response_status="processing",
                            )
                        return self._commit_processed_event(
                            event_id=event_id,
                            event_type=event_type,
                            order_id=order_id,
                            payment_attempt_id=attempt.id,
                            response_status="ignored",
                        )

                mismatch_reason = self._validate_and_record_paid_discrepancy(
                    source="webhook",
                    attempt=attempt,
                    session_rec=session_rec,
                    session_obj=session_data,
                    stripe_event_id=event_id,
                    event_livemode=event.get("livemode"),
                )
                if mismatch_reason is not None:
                    return self._record_ignored_stripe_event(
                        event_id=event_id,
                        event_type=event_type,
                        order_id=order_id,
                        payment_attempt_id=attempt.id,
                        response_status="mismatched",
                        reason=mismatch_reason,
                    )

                self._complete_verified_payment(
                    attempt=attempt,
                    session_rec=session_rec,
                    retrieved_sid=stripe_session_id,
                    stripe_event_id=event_id,
                    payment_intent_id=_read_session_field(
                        session_data, "payment_intent", None
                    ),
                )
                return self._commit_processed_event(
                    event_id=event_id,
                    event_type=event_type,
                    order_id=order_id,
                    payment_attempt_id=attempt.id,
                    response_status="success",
                )

            if session_rec.stripe_session_id is None and stripe_session_id:
                session_rec.stripe_session_id = stripe_session_id

            if event_type == "checkout.session.async_payment_failed":
                if attempt.status in ("initiated", "open", "processing", "cancelling"):
                    attempt.status = "failed"
                    session_rec.status = "failed"
                    self._enqueue_outbox_event(
                        attempt=attempt,
                        session_record=session_rec,
                        event_type="payment.failed",
                        stripe_event_id=event_id,
                    )
                return self._commit_processed_event(
                    event_id=event_id,
                    event_type=event_type,
                    order_id=order_id,
                    payment_attempt_id=attempt.id,
                    response_status="failed",
                )

            if event_type == "checkout.session.expired":
                if attempt.status in ("initiated", "open", "processing", "cancelling"):
                    attempt.status = "expired"
                    session_rec.status = "expired"
                    self._enqueue_outbox_event(
                        attempt=attempt,
                        session_record=session_rec,
                        event_type="payment.expired",
                        stripe_event_id=event_id,
                    )
                return self._commit_processed_event(
                    event_id=event_id,
                    event_type=event_type,
                    order_id=order_id,
                    payment_attempt_id=attempt.id,
                    response_status="expired",
                )

            return self._record_ignored_stripe_event(
                event_id=event_id,
                event_type=event_type,
                order_id=order_id,
                payment_attempt_id=attempt.id,
                response_status="ignored",
            )
        except IntegrityError:
            self._session.rollback()
            if self._repo.is_stripe_event_processed(event_id):
                return {"status": "already_processed", "event_id": event_id}
            raise
        except Exception:
            self._session.rollback()
            raise

    def _resolve_session_for_webhook(
        self,
        *,
        order_id: int,
        session_db_id: int | None,
        payment_attempt_id: int | None,
        stripe_session_id: str,
    ) -> StripeCheckoutSession | None:
        if payment_attempt_id is not None:
            return self._repo.get_stripe_session_by_attempt_id_for_update(
                payment_attempt_id
            )
        if session_db_id is not None:
            by_id = self._repo.get_stripe_session_by_id_for_update(session_db_id)
            if by_id is not None and by_id.order_id == order_id:
                return by_id
            by_stripe = self._repo.get_stripe_session_by_stripe_id_for_update(
                stripe_session_id
            )
            if by_stripe is not None and by_stripe.order_id == order_id:
                return by_stripe
            return by_id
        by_stripe = self._repo.get_stripe_session_by_stripe_id_for_update(
            stripe_session_id
        )
        if by_stripe is not None:
            return by_stripe
        return self._repo.get_latest_stripe_session_by_order_for_update(order_id)

    def _commit_processed_event(
        self,
        *,
        event_id: str,
        event_type: str,
        order_id: int,
        payment_attempt_id: int,
        response_status: str,
    ) -> dict[str, Any]:
        self._repo.record_stripe_event(
            StripeProcessedEvent(
                stripe_event_id=event_id,
                event_type=event_type,
                order_id=order_id,
                payment_attempt_id=payment_attempt_id,
            )
        )
        self._session.commit()
        return {"status": response_status, "event_id": event_id}

    def _recover_initiated_session_in_window(
        self,
        *,
        order_id: int,
        attempt_id: int,
        session_db_id: int,
        checkout_params: dict[str, Any],
    ) -> tuple[str | None, str | None, str]:
        """В безопасното окно възстановява или създава и регистрира Stripe сесия без DB lock при мрежовия повик."""
        try:
            recovered_create = self._stripe_client.create_checkout_session(
                **checkout_params
            )
        except Exception:  # noqa: BLE001
            return "deferred", None, "initiated"

        recovered_sid = str(recovered_create.id)
        recovered_url = _read_session_field(recovered_create, "url", None)

        try:
            self._repo.acquire_order_lock(order_id)
            attempt_rec = self._repo.get_attempt_by_id_for_update(attempt_id)
            session_rec = self._repo.get_stripe_session_by_id_for_update(session_db_id)
            closure_mid = self._repo.get_order_closure_for_update(order_id)
            if attempt_rec is None or session_rec is None:
                self._session.commit()
                return "skipped", None, "skipped"

            if session_rec.stripe_session_id is None:
                session_rec.stripe_session_id = recovered_sid
            if session_rec.checkout_url is None and recovered_url is not None:
                session_rec.checkout_url = str(recovered_url)

            if attempt_rec.status == "succeeded":
                if session_rec.status != "completed":
                    session_rec.status = "completed"
                self._session.commit()
                return "paid", session_rec.stripe_session_id, "succeeded"

            if attempt_rec.status in ("failed", "expired", "declined") or (
                closure_mid is not None
                and closure_mid.status in ("cancelled", "expired")
            ):
                final_sid = session_rec.stripe_session_id or recovered_sid
                self._session.commit()
                try:
                    self._stripe_client.expire_checkout_session(final_sid)
                except Exception as exc:  # noqa: BLE001
                    logger.warning(
                        "Failed to expire concurrently superseded Stripe session order_id=%s session_id=%s err=%s",
                        order_id,
                        final_sid,
                        type(exc).__name__,
                    )
                return "skipped", final_sid, attempt_rec.status

            if closure_mid is not None and closure_mid.status in (
                "cancelling",
                "expiring",
            ):
                final_sid = session_rec.stripe_session_id or recovered_sid
                self._session.commit()
                return "deferred", final_sid, attempt_rec.status

            if attempt_rec.status == "initiated":
                attempt_rec.status = "open"
                session_rec.status = "open"

            final_sid = session_rec.stripe_session_id
            next_local_status = attempt_rec.status
            self._session.commit()
            return None, final_sid, next_local_status
        except Exception:
            self._session.rollback()
            raise

    def reconcile_single_attempt(
        self, attempt_id: int, current_time: datetime.datetime
    ) -> str:
        """Сверява единичен неразрешен платежен опит със Stripe API без задържане на DB lock."""
        try:
            peek = self._session.get(PaymentAttempt, attempt_id)
            if peek is None:
                self._session.commit()
                return "skipped"

            order_id = peek.order_id
            self._repo.acquire_order_lock(order_id)
            attempt = self._repo.get_attempt_by_id_for_update(attempt_id)
            if attempt is None or attempt.status not in (
                "initiated",
                "open",
                "processing",
                "cancelling",
            ):
                self._session.commit()
                return "skipped"

            closure = self._repo.get_order_closure_for_update(order_id)
            if closure is not None and closure.status in ("cancelling", "expiring"):
                self._session.commit()
                return self.reconcile_interrupted_closure(order_id, current_time)

            curr_utc = _ensure_utc(current_time)
            is_time_expired = (
                attempt.order_expires_at is not None
                and _ensure_utc(attempt.order_expires_at) <= curr_utc
            )
            session_rec = self._repo.get_stripe_session_by_attempt_id_for_update(
                attempt.id
            )
            stripe_session_id = (
                session_rec.stripe_session_id if session_rec is not None else None
            )
            local_status = attempt.status

            if local_status == "initiated" and not stripe_session_id:
                if not self._ensure_initiated_within_safe_window(
                    attempt=attempt,
                    source="reconcile",
                    current_time=curr_utc,
                ):
                    self._session.commit()
                    return "deferred"

                if not is_time_expired:
                    self._session.commit()
                    return "deferred"

                if session_rec is None:
                    session_rec = StripeCheckoutSession(
                        payment_attempt_id=attempt.id,
                        order_id=order_id,
                        status="initiated",
                        amount_minor=attempt.amount_minor,
                        currency=attempt.currency,
                        mode=attempt.mode,
                        idempotency_key=attempt.attempt_key,
                    )
                    self._repo.add_stripe_session(session_rec)
                    self._session.flush()

                session_db_id = session_rec.id
                checkout_params = self._build_stripe_checkout_params(
                    order_id=order_id,
                    attempt_id=attempt.id,
                    session_db_id=session_db_id,
                    attempt_key=attempt.attempt_key,
                    idempotency_key=session_rec.idempotency_key,
                    line_items=list(attempt.line_items),
                )
                self._session.commit()

                outcome, stripe_session_id, local_status = (
                    self._recover_initiated_session_in_window(
                        order_id=order_id,
                        attempt_id=attempt_id,
                        session_db_id=session_db_id,
                        checkout_params=checkout_params,
                    )
                )
                if outcome is not None:
                    return outcome
                if not stripe_session_id:
                    return "deferred"
            elif not stripe_session_id:
                self._session.commit()
                return "deferred"
            else:
                session_db_id = session_rec.id  # type: ignore[union-attr]
                self._session.commit()
        except Exception:
            self._session.rollback()
            raise

        # Фаза 2: Четене на реалното състояние в Stripe извън DB заключване
        try:
            stripe_session = self._stripe_client.retrieve_checkout_session(
                stripe_session_id
            )
        except Exception:  # noqa: BLE001
            return "deferred"

        stripe_payment_status = _read_session_field(
            stripe_session, "payment_status", None
        )
        stripe_state = _read_session_field(stripe_session, "status", None)

        try:
            if stripe_payment_status == "paid":
                self._repo.acquire_order_lock(order_id)
                attempt_rec = self._repo.get_attempt_by_id_for_update(attempt_id)
                session_rec = self._repo.get_stripe_session_by_id_for_update(
                    session_db_id
                )
                if attempt_rec is None or session_rec is None:
                    self._record_discrepancy(
                        source="reconcile",
                        reason="invalid_attempt",
                        order_id=order_id,
                        payment_attempt_id=attempt_id,
                        stripe_session_id=stripe_session_id,
                    )
                    self._session.commit()
                    return "deferred"

                if attempt_rec.status == "succeeded":
                    if session_rec.status != "completed":
                        session_rec.status = "completed"
                    self._repo.clear_transient_order_closure(order_id)
                    self._session.commit()
                    return "paid"

                mismatch_reason = self._validate_and_record_paid_discrepancy(
                    source="reconcile",
                    attempt=attempt_rec,
                    session_rec=session_rec,
                    session_obj=stripe_session,
                )
                if mismatch_reason is not None:
                    self._session.commit()
                    return "deferred"

                self._complete_verified_payment(
                    attempt=attempt_rec,
                    session_rec=session_rec,
                    retrieved_sid=stripe_session_id,
                    payment_intent_id=_read_session_field(
                        stripe_session, "payment_intent", None
                    ),
                )
                self._session.commit()
                return "paid"

            if stripe_state == "expired":
                self._repo.acquire_order_lock(order_id)
                attempt_rec = self._repo.get_attempt_by_id_for_update(attempt_id)
                session_rec = self._repo.get_stripe_session_by_id_for_update(
                    session_db_id
                )
                if attempt_rec is not None and attempt_rec.status in (
                    "initiated",
                    "open",
                    "processing",
                    "cancelling",
                ):
                    attempt_rec.status = "expired"
                    if session_rec is not None:
                        session_rec.status = "expired"
                    self._enqueue_outbox_event(
                        attempt=attempt_rec,
                        session_record=session_rec,
                        event_type="payment.expired",
                    )
                    self._session.commit()
                    return "expired"
                self._session.commit()
                return "skipped"

            if not is_time_expired:
                if stripe_state == "complete" and stripe_payment_status != "paid":
                    self._repo.acquire_order_lock(order_id)
                    attempt_rec = self._repo.get_attempt_by_id_for_update(attempt_id)
                    session_rec = self._repo.get_stripe_session_by_id_for_update(
                        session_db_id
                    )
                    if attempt_rec is not None and attempt_rec.status in (
                        "initiated",
                        "open",
                    ):
                        attempt_rec.status = "processing"
                        if session_rec is not None:
                            session_rec.status = "processing"
                        self._enqueue_outbox_event(
                            attempt=attempt_rec,
                            session_record=session_rec,
                            event_type="payment.processing",
                        )
                        self._session.commit()
                        return "deferred"
                    status_now = attempt_rec.status if attempt_rec is not None else None
                    self._session.commit()
                    if status_now in ("succeeded", "failed", "expired", "declined"):
                        return "skipped"
                return "deferred"

            if local_status == "processing" or (
                stripe_state == "complete" and stripe_payment_status != "paid"
            ):
                return "deferred"

            if stripe_state == "open":
                try:
                    self._stripe_client.expire_checkout_session(stripe_session_id)
                except Exception as exc:  # noqa: BLE001
                    if "already expired" not in str(exc).lower():
                        return "deferred"

            self._repo.acquire_order_lock(order_id)
            attempt_rec = self._repo.get_attempt_by_id_for_update(attempt_id)
            session_rec = self._repo.get_stripe_session_by_id_for_update(session_db_id)
            if attempt_rec is not None and attempt_rec.status in (
                "initiated",
                "open",
                "cancelling",
            ):
                attempt_rec.status = "expired"
                if session_rec is not None:
                    session_rec.status = "expired"
                self._enqueue_outbox_event(
                    attempt=attempt_rec,
                    session_record=session_rec,
                    event_type="payment.expired",
                )
                self._session.commit()
                return "expired"

            self._session.commit()
            return "skipped"
        except Exception:
            self._session.rollback()
            raise

    def reconcile_interrupted_closure(
        self, order_id: int, current_time: datetime.datetime
    ) -> str:
        """Восстанавливает прерванную после записи cancelling/expiring отмену по Stripe без DB lock при I/O."""
        try:
            self._repo.acquire_order_lock(order_id)
            closure = self._repo.get_order_closure_for_update(order_id)
            if closure is None or closure.status not in ("cancelling", "expiring"):
                self._session.commit()
                return "skipped"

            final_closure_status = (
                "cancelled" if closure.status == "cancelling" else "expired"
            )
            closure_reason = closure.reason

            if (
                self._repo.get_succeeded_attempt_by_order_for_update(order_id)
                is not None
            ):
                self._repo.clear_transient_order_closure(order_id)
                self._session.commit()
                return "paid"

            active_attempt = self._repo.get_active_attempt_by_order_for_update(order_id)
            target_attempt = (
                active_attempt
                or self._repo.get_latest_attempt_by_order_for_update(order_id)
            )
            if target_attempt is None:
                self._finalize_order_closure_with_outbox(
                    order_id=order_id,
                    final_closure_status=final_closure_status,
                    reason=closure_reason,
                    attempt=None,
                    session_rec=None,
                    mark_attempt_expired=False,
                    emit_expired_event=False,
                )
                self._session.commit()
                return "expired"

            session_rec = self._repo.get_stripe_session_by_attempt_id_for_update(
                target_attempt.id
            )
            stripe_session_id = (
                session_rec.stripe_session_id if session_rec is not None else None
            )
            attempt_id = target_attempt.id
            session_db_id = session_rec.id if session_rec is not None else None
            target_status = target_attempt.status

            if not stripe_session_id:
                if target_status in ("cancelling", "failed", "expired", "declined"):
                    self._finalize_order_closure_with_outbox(
                        order_id=order_id,
                        final_closure_status=final_closure_status,
                        reason=closure_reason,
                        attempt=target_attempt,
                        session_rec=session_rec,
                        mark_attempt_expired=True,
                        emit_expired_event=True,
                    )
                    self._session.commit()
                    return "expired"
                self._session.commit()
                return "deferred"

            self._session.commit()
        except Exception:
            self._session.rollback()
            raise

        # Фаза 2: Проверка статуса сессии в Stripe без удержания блокировок БД
        try:
            stripe_session = self._stripe_client.retrieve_checkout_session(
                stripe_session_id
            )
        except Exception:  # noqa: BLE001
            return "deferred"

        stripe_payment_status = _read_session_field(
            stripe_session, "payment_status", None
        )
        stripe_state = _read_session_field(stripe_session, "status", None)

        if stripe_payment_status == "paid":
            try:
                self._repo.acquire_order_lock(order_id)
                attempt_rec = self._repo.get_attempt_by_id_for_update(attempt_id)
                session_rec = (
                    self._repo.get_stripe_session_by_id_for_update(session_db_id)
                    if session_db_id is not None
                    else None
                )
                if (
                    self._repo.get_succeeded_attempt_by_order_for_update(order_id)
                    is not None
                ) or (attempt_rec is not None and attempt_rec.status == "succeeded"):
                    self._repo.clear_transient_order_closure(order_id)
                    self._session.commit()
                    return "paid"

                if attempt_rec is None or session_rec is None:
                    self._record_discrepancy(
                        source="reconcile",
                        reason="invalid_attempt",
                        order_id=order_id,
                        payment_attempt_id=attempt_id,
                        stripe_session_id=stripe_session_id,
                    )
                    self._session.commit()
                    return "deferred"

                mismatch_reason = self._validate_and_record_paid_discrepancy(
                    source="reconcile",
                    attempt=attempt_rec,
                    session_rec=session_rec,
                    session_obj=stripe_session,
                )
                if mismatch_reason is not None:
                    if attempt_rec.status == "cancelling":
                        attempt_rec.status = "open"
                    if session_rec.status == "cancelling":
                        session_rec.status = "open"
                    self._repo.clear_transient_order_closure(order_id)
                    self._session.commit()
                    return "deferred"

                self._complete_verified_payment(
                    attempt=attempt_rec,
                    session_rec=session_rec,
                    retrieved_sid=stripe_session_id,
                    payment_intent_id=_read_session_field(
                        stripe_session, "payment_intent", None
                    ),
                )
                self._session.commit()
                return "paid"
            except Exception:
                self._session.rollback()
                raise

        if stripe_state == "complete":
            try:
                self._repo.acquire_order_lock(order_id)
                attempt_rec = self._repo.get_attempt_by_id_for_update(attempt_id)
                session_rec = (
                    self._repo.get_stripe_session_by_id_for_update(session_db_id)
                    if session_db_id is not None
                    else None
                )
                if (
                    self._repo.get_succeeded_attempt_by_order_for_update(order_id)
                    is not None
                ) or (attempt_rec is not None and attempt_rec.status == "succeeded"):
                    self._repo.clear_transient_order_closure(order_id)
                    self._session.commit()
                    return "paid"

                if attempt_rec is not None and attempt_rec.status in (
                    "failed",
                    "expired",
                    "declined",
                ):
                    self._finalize_order_closure_with_outbox(
                        order_id=order_id,
                        final_closure_status=final_closure_status,
                        reason=closure_reason,
                        attempt=attempt_rec,
                        session_rec=session_rec,
                        mark_attempt_expired=False,
                        emit_expired_event=True,
                    )
                    self._session.commit()
                    return "expired"

                if attempt_rec is not None and attempt_rec.status in (
                    "initiated",
                    "open",
                    "cancelling",
                    "processing",
                ):
                    was_proc = attempt_rec.status == "processing"
                    attempt_rec.status = "processing"
                    if session_rec is not None:
                        session_rec.status = "processing"
                    if not was_proc:
                        self._enqueue_outbox_event(
                            attempt=attempt_rec,
                            session_record=session_rec,
                            event_type="payment.processing",
                        )
                self._repo.clear_transient_order_closure(order_id)
                self._session.commit()
                return "deferred"
            except Exception:
                self._session.rollback()
                raise

        if stripe_state == "open":
            try:
                self._stripe_client.expire_checkout_session(stripe_session_id)
            except Exception as exc:  # noqa: BLE001
                if "already expired" not in str(exc).lower():
                    return "deferred"
        elif stripe_state != "expired":
            return "deferred"

        # Фаза 3: Подтверждённый expire у Stripe -> финализируем отмену в БД
        try:
            self._repo.acquire_order_lock(order_id)
            if (
                self._repo.get_succeeded_attempt_by_order_for_update(order_id)
                is not None
            ):
                self._repo.clear_transient_order_closure(order_id)
                self._session.commit()
                return "paid"

            other_active = self._repo.get_active_attempt_by_order_for_update(order_id)
            if other_active is not None and other_active.id != attempt_id:
                self._session.commit()
                return "deferred"

            attempt_rec = self._repo.get_attempt_by_id_for_update(attempt_id)
            session_rec = (
                self._repo.get_stripe_session_by_id_for_update(session_db_id)
                if session_db_id is not None
                else None
            )
            self._finalize_order_closure_with_outbox(
                order_id=order_id,
                final_closure_status=final_closure_status,
                reason=closure_reason,
                attempt=attempt_rec,
                session_rec=session_rec,
                mark_attempt_expired=True,
                emit_expired_event=True,
            )
            self._session.commit()
            return "expired"
        except Exception:
            self._session.rollback()
            raise

    def _enqueue_refund_outbox_event(
        self,
        *,
        refund: PaymentRefund,
        event_type: str,
        stripe_event_id: str | None = None,
        failure_reason: str | None = None,
        occurred_at: datetime.datetime | None = None,
    ) -> None:
        now = occurred_at or datetime.datetime.now(datetime.UTC)
        payload: dict[str, Any] = {
            "order_id": refund.order_id,
            "payment_attempt_id": refund.payment_attempt_id,
            "attempt_key": f"order_{refund.order_id}_refund_{refund.id}",
            "stripe_session_id": None,
            "stripe_event_id": stripe_event_id,
            "stripe_refund_id": refund.stripe_refund_id,
            "amount_minor": refund.amount_minor,
            "currency": refund.currency.upper(),
            "mode": refund.mode,
        }
        if failure_reason:
            payload["failure_reason"] = failure_reason
        self._repo.record_outbox_event_idempotent(
            event_id=str(uuid.uuid4()),
            payment_attempt_id=refund.payment_attempt_id,
            order_id=refund.order_id,
            event_type=event_type,
            payload=payload,
            occurred_at=now,
            request_id=refund.request_id,
        )

    def _to_refund_response(self, refund: PaymentRefund) -> InternalRefundResponse:
        return InternalRefundResponse(
            refund_id=refund.id,
            order_id=refund.order_id,
            payment_attempt_id=refund.payment_attempt_id,
            status=refund.status,
            amount_minor=refund.amount_minor,
            currency=refund.currency,
            stripe_refund_id=refund.stripe_refund_id,
        )

    def request_refund(
        self,
        order_id: int,
        payload: InternalRefundRequest,
    ) -> InternalRefundResponse:
        """Регистрира пълно възстановяване в БД (изпълнява се извън HTTP/DB транзакцията през outbox)."""
        try:
            self._repo.acquire_order_lock(order_id)
            existing = self._repo.get_refund_by_order_id_for_update(order_id)
            if existing is not None:
                if (
                    payload.amount_minor != existing.amount_minor
                    or payload.currency.upper() != existing.currency.upper()
                ):
                    raise InvalidPaymentAmount(
                        "Refund amount or currency does not match existing full refund"
                    )
                resp = self._to_refund_response(existing)
                self._session.commit()
                return resp

            attempt = self._repo.get_succeeded_attempt_by_order_for_update(order_id)
            if attempt is None:
                raise PaymentStateConflict(
                    current_status="not_paid",
                    message=f"No succeeded payment found for order {order_id}",
                )

            if (
                payload.amount_minor != attempt.amount_minor
                or payload.currency.upper() != attempt.currency.upper()
            ):
                raise InvalidPaymentAmount(
                    "Only full refunds matching the paid order amount are supported"
                )

            session_rec = self._repo.get_stripe_session_by_attempt_id_for_update(
                attempt.id
            )
            now = datetime.datetime.now(datetime.UTC)
            refund = PaymentRefund(
                order_id=order_id,
                payment_attempt_id=attempt.id,
                idempotency_key=f"refund_order_{order_id}_attempt_{attempt.id}",
                stripe_payment_intent_id=(
                    session_rec.stripe_payment_intent_id if session_rec else None
                ),
                amount_minor=attempt.amount_minor,
                currency=attempt.currency.upper(),
                mode=attempt.mode,
                status="pending",
                retry_count=0,
                next_retry_at=now,
                request_id=get_request_id(),
                created_at=now,
                updated_at=now,
            )
            self._repo.add_refund(refund)
            self._session.flush()
            resp = self._to_refund_response(refund)
            self._session.commit()
            return resp
        except Exception:
            self._session.rollback()
            raise

    def _mark_stripe_refund_superseded(
        self, refund: PaymentRefund, old_stripe_refund_id: str | None
    ) -> None:
        if not old_stripe_refund_id:
            return
        existing = list(refund.superseded_stripe_refund_ids or [])
        if old_stripe_refund_id not in existing:
            refund.superseded_stripe_refund_ids = [*existing, old_stripe_refund_id]

    def _is_stale_refund_event(
        self, refund: PaymentRefund, stripe_refund_id: str | None
    ) -> bool:
        if not stripe_refund_id:
            return False
        if stripe_refund_id in (refund.superseded_stripe_refund_ids or []):
            return True
        return bool(
            refund.stripe_refund_id and stripe_refund_id != refund.stripe_refund_id
        )

    def _finalize_refund_succeeded(
        self,
        refund: PaymentRefund,
        *,
        stripe_refund_id: str | None,
        payment_intent_id: str | None,
        stripe_event_id: str | None = None,
        now: datetime.datetime | None = None,
        late_after_failure: bool = False,
        emit_outbox: bool = True,
    ) -> None:
        ts = now or datetime.datetime.now(datetime.UTC)
        latest_fail_at = self._repo.get_latest_failed_after_succeeded_at(
            refund.order_id
        )
        if latest_fail_at is not None and _ensure_utc(ts) <= _ensure_utc(
            latest_fail_at
        ):
            ts = _ensure_utc(latest_fail_at) + datetime.timedelta(microseconds=1)
        if stripe_refund_id:
            if refund.stripe_refund_id and refund.stripe_refund_id != stripe_refund_id:
                self._mark_stripe_refund_superseded(refund, refund.stripe_refund_id)
            refund.stripe_refund_id = stripe_refund_id
        if payment_intent_id and not refund.stripe_payment_intent_id:
            refund.stripe_payment_intent_id = payment_intent_id
        if late_after_failure and not self._repo.has_refund_discrepancy(
            order_id=refund.order_id,
            reason="late_refund_succeeded_after_failure",
        ):
            self._record_discrepancy(
                source="refund",
                reason="late_refund_succeeded_after_failure",
                order_id=refund.order_id,
                payment_attempt_id=refund.payment_attempt_id,
                stripe_event_id=stripe_event_id,
                expected_amount_minor=refund.amount_minor,
                actual_amount_minor=refund.amount_minor,
                expected_currency=refund.currency,
                actual_currency=refund.currency,
                details={"stripe_refund_id": refund.stripe_refund_id},
            )
        refund.status = "succeeded"
        refund.completed_at = ts
        refund.updated_at = ts
        refund.last_error = None
        if emit_outbox:
            self._enqueue_refund_outbox_event(
                refund=refund,
                event_type="payment.refunded",
                stripe_event_id=stripe_event_id,
                occurred_at=ts,
            )
            record_refund_outcome("succeeded")

    def _finalize_refund_failed(
        self,
        refund: PaymentRefund,
        *,
        reason: str,
        error_message: str,
        stripe_event_id: str | None = None,
        now: datetime.datetime | None = None,
    ) -> None:
        ts = now or datetime.datetime.now(datetime.UTC)
        refund.status = "failed"
        refund.completed_at = ts
        refund.updated_at = ts
        refund.last_error = error_message[:1000]
        if not self._repo.has_refund_discrepancy(
            order_id=refund.order_id,
            reason=reason,
        ):
            self._record_discrepancy(
                source="refund",
                reason=reason,
                order_id=refund.order_id,
                payment_attempt_id=refund.payment_attempt_id,
                stripe_event_id=stripe_event_id,
                expected_amount_minor=refund.amount_minor,
                expected_currency=refund.currency,
                details={
                    "stripe_refund_id": refund.stripe_refund_id,
                    "error": error_message[:300],
                },
            )
        self._enqueue_refund_outbox_event(
            refund=refund,
            event_type="payment.refund_failed",
            stripe_event_id=stripe_event_id,
            failure_reason=reason,
            occurred_at=ts,
        )
        record_refund_outcome("failed")

    def _record_refund_evaluation_discrepancy(
        self,
        refund: PaymentRefund,
        evaluation: _StripeRefundsEvaluation,
        *,
        stripe_event_id: str | None = None,
    ) -> str:
        reason_map = {
            "partial_succeeded": "partial_refund_amount_mismatch",
            "over_refunded": "refund_amount_mismatch",
            "currency_mismatch": "refund_currency_mismatch",
            "amount_mismatch": "refund_amount_mismatch",
        }
        reason = reason_map.get(evaluation.kind, "refund_amount_mismatch")
        details: dict[str, Any] = {
            "evaluation_kind": evaluation.kind,
            "stripe_refund_id": evaluation.stripe_refund_id or refund.stripe_refund_id,
            "has_pending": evaluation.has_pending,
            "succeeded_count": evaluation.succeeded_count,
        }
        if not self._repo.has_refund_discrepancy(
            order_id=refund.order_id,
            reason=reason,
        ):
            self._record_discrepancy(
                source="refund",
                reason=reason,
                order_id=refund.order_id,
                payment_attempt_id=refund.payment_attempt_id,
                stripe_event_id=stripe_event_id,
                expected_amount_minor=refund.amount_minor,
                actual_amount_minor=evaluation.actual_amount_minor,
                expected_currency=refund.currency.upper(),
                actual_currency=evaluation.actual_currency,
                details=details,
            )
        record_refund_failure("amount_mismatch")
        return reason

    def _record_refund_failed_after_succeeded(
        self,
        refund: PaymentRefund,
        *,
        stripe_refund_id: str | None,
        failure_reason: str,
        stripe_event_id: str | None = None,
        actual_amount_minor: int | None = None,
        actual_currency: str | None = None,
        event_type: str = "refund.failed",
        now: datetime.datetime | None = None,
    ) -> None:
        ts = now or datetime.datetime.now(datetime.UTC)
        details: dict[str, Any] = {
            "stripe_refund_id": stripe_refund_id or refund.stripe_refund_id,
            "event_type": event_type,
            "failure_reason": failure_reason,
            "previous_status": "succeeded",
        }
        self._record_discrepancy(
            source="refund",
            reason="refund_failed_after_succeeded",
            order_id=refund.order_id,
            payment_attempt_id=refund.payment_attempt_id,
            stripe_event_id=stripe_event_id,
            expected_amount_minor=refund.amount_minor,
            actual_amount_minor=actual_amount_minor,
            expected_currency=refund.currency.upper(),
            actual_currency=actual_currency,
            details=details,
        )
        refund.last_error = f"refund_failed_after_succeeded: {failure_reason}"[:1000]
        refund.updated_at = ts
        record_refund_failure("refund_failed_after_succeeded")
        self._enqueue_refund_outbox_event(
            refund=refund,
            event_type="payment.refund_failed",
            stripe_event_id=stripe_event_id,
            failure_reason="refund_failed_after_succeeded",
            occurred_at=ts,
        )

    def _fetch_stripe_refunds_for_payment_intent(
        self,
        *,
        payment_intent_id: str | None,
        stripe_refund_id: str | None,
        stripe_session_id: str | None,
    ) -> tuple[str | None, list[Any]]:
        """Извлича текущите refund обекти от Stripe ИЗВЪН DB транзакция."""
        resolved_pi = payment_intent_id
        if not resolved_pi and stripe_session_id:
            cs = self._stripe_client.retrieve_checkout_session(stripe_session_id)
            raw_pi = _read_session_field(cs, "payment_intent", None)
            if raw_pi:
                resolved_pi = str(raw_pi)
        if resolved_pi:
            return resolved_pi, list(
                self._stripe_client.list_refunds(payment_intent=resolved_pi)
            )
        if stripe_refund_id:
            return None, [self._stripe_client.retrieve_refund(stripe_refund_id)]
        raise stripe.InvalidRequestError(
            "Missing payment_intent and stripe_refund_id for reconciliation",
            param="payment_intent",
        )

    def _classify_refund_exception(self, exc: Exception) -> tuple[str, bool, str]:
        if isinstance(
            exc,
            (StripeNotConfigured, stripe.AuthenticationError, stripe.PermissionError),
        ):
            return "config_error", True, f"{type(exc).__name__}: {exc}"
        if isinstance(exc, (stripe.APIConnectionError, TimeoutError, OSError)):
            return "timeout", True, f"{type(exc).__name__}: {exc}"
        if isinstance(exc, stripe.RateLimitError):
            return "stripe_transient_error", True, f"{type(exc).__name__}: {exc}"
        if isinstance(exc, (stripe.InvalidRequestError, stripe.CardError)):
            return "stripe_permanent_error", False, f"{type(exc).__name__}: {exc}"
        if isinstance(exc, stripe.APIError):
            http_status = getattr(exc, "http_status", None)
            if http_status is not None and 400 <= int(http_status) < 500:
                return "stripe_permanent_error", False, f"{type(exc).__name__}: {exc}"
            return "stripe_transient_error", True, f"{type(exc).__name__}: {exc}"
        return "stripe_transient_error", True, f"{type(exc).__name__}: {exc}"

    def process_single_refund(
        self,
        refund_id: int,
        *,
        now: datetime.datetime | None = None,
    ) -> str:
        """Изпълнява или сверява един чакащ refund към Stripe извън DB транзакция с backoff, jitter и idempotency."""
        current_time = now or datetime.datetime.now(datetime.UTC)
        _, _, _, idempotency_window_seconds = self._get_refund_policy()

        # Фаза 1: Кратка транзакция за захват и снимка на параметрите
        try:
            peek = self._session.get(PaymentRefund, refund_id)
            if peek is None:
                self._session.commit()
                return "skipped"
            order_id = peek.order_id
            self._repo.acquire_order_lock(order_id)
            refund = self._repo.get_refund_by_id_for_update(refund_id)
            if refund is None or refund.status in ("succeeded", "failed"):
                self._session.commit()
                return "skipped"
            if refund.next_retry_at and _ensure_utc(refund.next_retry_at) > _ensure_utc(
                current_time
            ):
                self._session.commit()
                return "deferred"
            if refund.status == "pending":
                refund.status = "submitting"
                refund.updated_at = current_time

            session_rec = self._repo.get_stripe_session_by_attempt_id_for_update(
                refund.payment_attempt_id
            )
            snapshot_order_id = refund.order_id
            snapshot_attempt_id = refund.payment_attempt_id
            snapshot_status = refund.status
            snapshot_retry_count = refund.retry_count
            snapshot_idempotency_key = refund.idempotency_key
            snapshot_stripe_refund_id = refund.stripe_refund_id
            snapshot_superseded_ids = frozenset(
                refund.superseded_stripe_refund_ids or []
            )
            snapshot_payment_intent_id = refund.stripe_payment_intent_id or (
                session_rec.stripe_payment_intent_id if session_rec else None
            )
            snapshot_stripe_session_id = (
                session_rec.stripe_session_id if session_rec else None
            )
            snapshot_amount_minor = refund.amount_minor
            snapshot_currency = refund.currency.upper()
            snapshot_created_at = _ensure_utc(refund.created_at)
            self._session.commit()
        except Exception:
            self._session.rollback()
            raise

        # Фаза 2: Комуникация със Stripe извън DB транзакция
        resolved_pi = snapshot_payment_intent_id
        evaluation: _StripeRefundsEvaluation | None = None
        failure_kind: str | None = None
        failure_retryable = False
        failure_msg = ""
        idempotency_expired = (
            _ensure_utc(current_time) - snapshot_created_at
        ).total_seconds() >= idempotency_window_seconds
        should_list_before_create = (
            idempotency_expired
            or snapshot_status == "pending_confirmation"
            or snapshot_retry_count > 0
            or bool(snapshot_superseded_ids)
            or "_manual_" in snapshot_idempotency_key
        )

        try:
            if not resolved_pi and snapshot_stripe_session_id:
                cs = self._stripe_client.retrieve_checkout_session(
                    snapshot_stripe_session_id
                )
                raw_pi = _read_session_field(cs, "payment_intent", None)
                if raw_pi:
                    resolved_pi = str(raw_pi)

            if snapshot_stripe_refund_id:
                retrieved = self._stripe_client.retrieve_refund(
                    snapshot_stripe_refund_id
                )
                ev_single = _evaluate_stripe_refunds(
                    expected_amount_minor=snapshot_amount_minor,
                    expected_currency=snapshot_currency,
                    preferred_refund_id=snapshot_stripe_refund_id,
                    stripe_refunds=[retrieved],
                    ignored_failed_refund_ids=snapshot_superseded_ids,
                )
                if (
                    ev_single.kind
                    in (
                        "partial_succeeded",
                        "amount_mismatch",
                        "currency_mismatch",
                        "failed",
                        "none",
                    )
                    and resolved_pi
                ):
                    all_refunds = self._stripe_client.list_refunds(
                        payment_intent=resolved_pi
                    )
                    evaluation = _evaluate_stripe_refunds(
                        expected_amount_minor=snapshot_amount_minor,
                        expected_currency=snapshot_currency,
                        preferred_refund_id=snapshot_stripe_refund_id,
                        stripe_refunds=all_refunds,
                        ignored_failed_refund_ids=snapshot_superseded_ids,
                    )
                else:
                    evaluation = ev_single
            else:
                if not resolved_pi:
                    raise stripe.InvalidRequestError(
                        "Missing payment_intent for refund",
                        param="payment_intent",
                    )
                # Преди повтор при изтекъл idempotency прозорец или след ръчен повтор/таймаут винаги сверяваме по payment_intent.
                if should_list_before_create:
                    existing_refunds = self._stripe_client.list_refunds(
                        payment_intent=resolved_pi
                    )
                    ev_existing = _evaluate_stripe_refunds(
                        expected_amount_minor=snapshot_amount_minor,
                        expected_currency=snapshot_currency,
                        preferred_refund_id=None,
                        stripe_refunds=existing_refunds,
                        ignored_failed_refund_ids=snapshot_superseded_ids,
                    )
                    if ev_existing.kind != "none":
                        evaluation = ev_existing

                if evaluation is None:
                    try:
                        created = self._stripe_client.create_refund(
                            payment_intent=resolved_pi,
                            amount=snapshot_amount_minor,
                            idempotency_key=snapshot_idempotency_key,
                            metadata={
                                "order_id": str(snapshot_order_id),
                                "payment_attempt_id": str(snapshot_attempt_id),
                            },
                        )
                        ev_created = _evaluate_stripe_refunds(
                            expected_amount_minor=snapshot_amount_minor,
                            expected_currency=snapshot_currency,
                            preferred_refund_id=None,
                            stripe_refunds=[created],
                            ignored_failed_refund_ids=snapshot_superseded_ids,
                        )
                        if (
                            ev_created.kind
                            in (
                                "partial_succeeded",
                                "amount_mismatch",
                                "currency_mismatch",
                            )
                            and resolved_pi
                        ):
                            all_refunds = self._stripe_client.list_refunds(
                                payment_intent=resolved_pi
                            )
                            evaluation = _evaluate_stripe_refunds(
                                expected_amount_minor=snapshot_amount_minor,
                                expected_currency=snapshot_currency,
                                preferred_refund_id=ev_created.stripe_refund_id,
                                stripe_refunds=all_refunds,
                                ignored_failed_refund_ids=snapshot_superseded_ids,
                            )
                        else:
                            evaluation = ev_created
                    except Exception as create_exc:
                        if _is_charge_already_refunded_error(create_exc):
                            # Не считаме charge_already_refunded за грешка -> сверяваме с реалните refund-и в Stripe
                            existing_refunds = self._stripe_client.list_refunds(
                                payment_intent=resolved_pi
                            )
                            evaluation = _evaluate_stripe_refunds(
                                expected_amount_minor=snapshot_amount_minor,
                                expected_currency=snapshot_currency,
                                preferred_refund_id=None,
                                stripe_refunds=existing_refunds,
                                ignored_failed_refund_ids=snapshot_superseded_ids,
                            )
                        else:
                            raise
        except Exception as exc:  # noqa: BLE001
            failure_kind, failure_retryable, failure_msg = (
                self._classify_refund_exception(exc)
            )

        # Фаза 3: Запис на резултата в кратка транзакция под advisory lock
        done_time = now or datetime.datetime.now(datetime.UTC)
        try:
            self._repo.acquire_order_lock(order_id)
            refund = self._repo.get_refund_by_id_for_update(refund_id)
            if refund is None:
                self._session.commit()
                return "skipped"
            if refund.status == "succeeded":
                self._session.commit()
                return "already_succeeded"
            if refund.status == "failed":
                self._session.commit()
                return "already_failed"

            if resolved_pi and not refund.stripe_payment_intent_id:
                refund.stripe_payment_intent_id = resolved_pi

            if failure_kind is not None:
                record_refund_failure(failure_kind)
                refund.last_error = failure_msg[:1000]
                refund.updated_at = done_time
                if failure_retryable:
                    # Счётчикът на опитите сам НИКОГА не превежда возврата в failed.
                    refund.retry_count += 1
                    delay = self._compute_refund_backoff_seconds(refund.retry_count)
                    refund.status = "pending_confirmation"
                    refund.next_retry_at = done_time + datetime.timedelta(seconds=delay)
                    self._session.commit()
                    return "retry_scheduled"
                self._finalize_refund_failed(
                    refund,
                    reason=failure_kind,
                    error_message=failure_msg,
                    now=done_time,
                )
                self._session.commit()
                return "failed"

            assert evaluation is not None
            if evaluation.stripe_refund_id and evaluation.kind in (
                "full_succeeded",
                "pending",
            ):
                if (
                    refund.stripe_refund_id
                    and refund.stripe_refund_id != evaluation.stripe_refund_id
                ):
                    self._mark_stripe_refund_superseded(refund, refund.stripe_refund_id)
                refund.stripe_refund_id = evaluation.stripe_refund_id
            elif evaluation.stripe_refund_id and not refund.stripe_refund_id:
                refund.stripe_refund_id = evaluation.stripe_refund_id
            if evaluation.payment_intent_id and not refund.stripe_payment_intent_id:
                refund.stripe_payment_intent_id = evaluation.payment_intent_id

            if evaluation.kind == "full_succeeded":
                self._finalize_refund_succeeded(
                    refund,
                    stripe_refund_id=evaluation.stripe_refund_id,
                    payment_intent_id=evaluation.payment_intent_id or resolved_pi,
                    now=done_time,
                )
                self._session.commit()
                return "succeeded"

            if evaluation.kind in (
                "partial_succeeded",
                "over_refunded",
                "currency_mismatch",
                "amount_mismatch",
            ):
                self._record_refund_evaluation_discrepancy(refund, evaluation)
                refund.retry_count += 1
                delay = self._compute_refund_backoff_seconds(refund.retry_count)
                refund.status = "pending_confirmation"
                refund.last_error = (
                    f"{evaluation.kind}: actual={evaluation.actual_amount_minor} "
                    f"{evaluation.actual_currency or ''} expected={refund.amount_minor} {refund.currency}"
                )[:1000]
                refund.updated_at = done_time
                refund.next_retry_at = done_time + datetime.timedelta(seconds=delay)
                self._session.commit()
                return "discrepancy"

            if evaluation.kind == "failed":
                record_refund_failure("stripe_refund_failed")
                self._finalize_refund_failed(
                    refund,
                    reason="stripe_refund_failed",
                    error_message=(
                        f"Stripe refund status=failed: {evaluation.failure_reason or 'failed'}"
                    ),
                    now=done_time,
                )
                self._session.commit()
                return "failed"

            # pending или none -> проверяваме все по-рядко (exponential backoff + jitter, до 1 час)
            refund.retry_count += 1
            delay = self._compute_refund_backoff_seconds(refund.retry_count)
            refund.status = "pending_confirmation"
            refund.updated_at = done_time
            refund.next_retry_at = done_time + datetime.timedelta(seconds=delay)
            self._session.commit()
            return "pending_confirmation"
        except Exception:
            self._session.rollback()
            raise

    def process_pending_refunds(
        self,
        *,
        limit: int = 50,
        now: datetime.datetime | None = None,
    ) -> dict[str, int]:
        """Обработва партида чакащи и висящи refund заявки."""
        current_time = now or datetime.datetime.now(datetime.UTC)
        with (
            self._session.begin_nested()
            if self._session.in_transaction()
            else (self._session.begin())
        ):
            due_ids = list(self._repo.list_due_refund_ids(current_time, limit=limit))
        stats = {
            "checked": len(due_ids),
            "succeeded": 0,
            "failed": 0,
            "pending_confirmation": 0,
            "retry_scheduled": 0,
            "discrepancy": 0,
            "skipped": 0,
            "deferred": 0,
        }
        for rid in due_ids:
            try:
                outcome = self.process_single_refund(rid, now=now)
                if outcome in stats:
                    stats[outcome] += 1
            except Exception as exc:  # noqa: BLE001
                logger.warning(
                    "Unexpected error processing refund_id=%s error=%s",
                    rid,
                    type(exc).__name__,
                )
                stats["deferred"] += 1
        return stats

    def _process_charge_refunded_webhook(
        self,
        *,
        event_id: str,
        order_id: int,
        payment_intent_id: str | None,
    ) -> dict[str, Any]:
        """charge.refunded НЕ е потвърждение -> сигнал за извличане на текущите refund-и от Stripe извън DB транзакция."""
        # Фаза 1: Кратка снимка и commit ПРЕДИ мрежовия разговор със Stripe
        try:
            self._repo.acquire_order_lock(order_id)
            if self._repo.is_stripe_event_processed(event_id):
                self._session.commit()
                return {"status": "already_processed", "event_id": event_id}

            refund = self._repo.get_refund_by_order_id_for_update(order_id)
            if refund is None:
                return self._record_ignored_stripe_event(
                    event_id=event_id,
                    event_type="charge.refunded",
                    order_id=order_id,
                    response_status="ignored",
                    reason="refund_not_found",
                )

            if refund.mode != settings.stripe_mode:
                self._record_discrepancy(
                    source="refund",
                    reason="attempt_mode_mismatch",
                    order_id=order_id,
                    payment_attempt_id=refund.payment_attempt_id,
                    stripe_event_id=event_id,
                )
                return self._record_ignored_stripe_event(
                    event_id=event_id,
                    event_type="charge.refunded",
                    order_id=order_id,
                    payment_attempt_id=refund.payment_attempt_id,
                    response_status="mismatched",
                    reason="attempt_mode_mismatch",
                )

            session_rec = self._repo.get_stripe_session_by_attempt_id_for_update(
                refund.payment_attempt_id
            )
            snapshot_refund_id = refund.id
            snapshot_attempt_id = refund.payment_attempt_id
            snapshot_stripe_refund_id = refund.stripe_refund_id
            snapshot_superseded_ids = frozenset(
                refund.superseded_stripe_refund_ids or []
            )
            snapshot_pi = (
                refund.stripe_payment_intent_id
                or payment_intent_id
                or (session_rec.stripe_payment_intent_id if session_rec else None)
            )
            snapshot_session_id = session_rec.stripe_session_id if session_rec else None
            snapshot_amount = refund.amount_minor
            snapshot_currency = refund.currency.upper()
            self._session.commit()
        except Exception:
            self._session.rollback()
            raise

        # Фаза 2: Заявка към Stripe ИЗВЪН DB транзакция
        try:
            resolved_pi, stripe_refunds = self._fetch_stripe_refunds_for_payment_intent(
                payment_intent_id=snapshot_pi,
                stripe_refund_id=snapshot_stripe_refund_id,
                stripe_session_id=snapshot_session_id,
            )
            evaluation = _evaluate_stripe_refunds(
                expected_amount_minor=snapshot_amount,
                expected_currency=snapshot_currency,
                preferred_refund_id=snapshot_stripe_refund_id,
                stripe_refunds=stripe_refunds,
                ignored_failed_refund_ids=snapshot_superseded_ids,
            )
        except Exception as exc:  # noqa: BLE001
            # Не можем да потвърдим -> не закриваме поръчката, изтегляме проверката по-напред
            now = datetime.datetime.now(datetime.UTC)
            try:
                self._repo.acquire_order_lock(order_id)
                refund = self._repo.get_refund_by_id_for_update(snapshot_refund_id)
                if refund is not None and refund.status not in ("succeeded", "failed"):
                    refund.next_retry_at = now
                    refund.last_error = (
                        f"charge.refunded fetch failed: {type(exc).__name__}: {exc}"[
                            :1000
                        ]
                    )
                    refund.updated_at = now
                self._session.commit()
            except Exception:
                self._session.rollback()
                raise
            return {
                "status": "deferred",
                "event_id": event_id,
                "reason": "stripe_fetch_failed",
            }

        # Фаза 3: Прилагане на потвърденото състояние от Stripe под order lock
        try:
            self._repo.acquire_order_lock(order_id)
            if self._repo.is_stripe_event_processed(event_id):
                self._session.commit()
                return {"status": "already_processed", "event_id": event_id}

            refund = self._repo.get_refund_by_id_for_update(snapshot_refund_id)
            if refund is None:
                return self._record_ignored_stripe_event(
                    event_id=event_id,
                    event_type="charge.refunded",
                    order_id=order_id,
                    payment_attempt_id=snapshot_attempt_id,
                    response_status="ignored",
                    reason="refund_not_found",
                )

            if resolved_pi and not refund.stripe_payment_intent_id:
                refund.stripe_payment_intent_id = resolved_pi
            if evaluation.stripe_refund_id and not refund.stripe_refund_id:
                refund.stripe_refund_id = evaluation.stripe_refund_id

            if refund.status == "succeeded":
                if evaluation.kind in (
                    "failed",
                    "partial_succeeded",
                    "none",
                    "currency_mismatch",
                    "amount_mismatch",
                ):
                    self._record_refund_failed_after_succeeded(
                        refund,
                        stripe_refund_id=evaluation.stripe_refund_id,
                        failure_reason=evaluation.failure_reason or evaluation.kind,
                        stripe_event_id=event_id,
                        actual_amount_minor=evaluation.actual_amount_minor,
                        actual_currency=evaluation.actual_currency,
                        event_type="charge.refunded",
                    )
                    return self._commit_processed_event(
                        event_id=event_id,
                        event_type="charge.refunded",
                        order_id=order_id,
                        payment_attempt_id=refund.payment_attempt_id,
                        response_status="discrepancy",
                    )
                return self._commit_processed_event(
                    event_id=event_id,
                    event_type="charge.refunded",
                    order_id=order_id,
                    payment_attempt_id=refund.payment_attempt_id,
                    response_status="already_refunded",
                )

            if evaluation.kind == "full_succeeded":
                self._finalize_refund_succeeded(
                    refund,
                    stripe_refund_id=evaluation.stripe_refund_id,
                    payment_intent_id=evaluation.payment_intent_id or resolved_pi,
                    stripe_event_id=event_id,
                    late_after_failure=(refund.status == "failed"),
                )
                return self._commit_processed_event(
                    event_id=event_id,
                    event_type="charge.refunded",
                    order_id=order_id,
                    payment_attempt_id=refund.payment_attempt_id,
                    response_status="refunded",
                )

            if evaluation.kind in (
                "partial_succeeded",
                "over_refunded",
                "currency_mismatch",
                "amount_mismatch",
            ):
                self._record_refund_evaluation_discrepancy(
                    refund, evaluation, stripe_event_id=event_id
                )
                return self._commit_processed_event(
                    event_id=event_id,
                    event_type="charge.refunded",
                    order_id=order_id,
                    payment_attempt_id=refund.payment_attempt_id,
                    response_status="discrepancy",
                )

            if evaluation.kind == "failed" and refund.status != "failed":
                record_refund_failure("stripe_refund_failed")
                self._finalize_refund_failed(
                    refund,
                    reason="stripe_refund_failed",
                    error_message=(
                        f"Stripe charge.refunded check found status=failed: {evaluation.failure_reason or 'failed'}"
                    ),
                    stripe_event_id=event_id,
                )
                return self._commit_processed_event(
                    event_id=event_id,
                    event_type="charge.refunded",
                    order_id=order_id,
                    payment_attempt_id=refund.payment_attempt_id,
                    response_status="failed",
                )

            if evaluation.kind == "pending":
                if refund.status == "pending":
                    refund.status = "pending_confirmation"
                return self._commit_processed_event(
                    event_id=event_id,
                    event_type="charge.refunded",
                    order_id=order_id,
                    payment_attempt_id=refund.payment_attempt_id,
                    response_status="pending_confirmation",
                )

            return self._commit_processed_event(
                event_id=event_id,
                event_type="charge.refunded",
                order_id=order_id,
                payment_attempt_id=refund.payment_attempt_id,
                response_status="ignored",
            )
        except Exception:
            self._session.rollback()
            raise

    def _process_refund_webhook(
        self,
        *,
        event_id: str,
        event_type: str,
        obj_data: dict[str, Any],
    ) -> dict[str, Any]:
        expected_livemode = settings.stripe_mode == "live"
        if "livemode" in obj_data and obj_data["livemode"] != expected_livemode:
            self._record_discrepancy(
                source="refund",
                reason="mode_mismatch",
                stripe_event_id=event_id,
                details={
                    "expected_livemode": expected_livemode,
                    "object_livemode": obj_data.get("livemode"),
                },
            )
            return self._record_ignored_stripe_event(
                event_id=event_id,
                event_type=event_type,
                response_status="ignored",
                reason="mode_mismatch",
            )

        metadata = obj_data.get("metadata") or {}
        order_id = _parse_optional_int(metadata.get("order_id"))
        stripe_refund_id: str | None = None
        payment_intent_id: str | None = None
        if event_type == "charge.refunded":
            raw_pi = obj_data.get("payment_intent")
            payment_intent_id = str(raw_pi) if raw_pi else None
        else:
            raw_rid = obj_data.get("id")
            stripe_refund_id = str(raw_rid) if raw_rid else None
            raw_pi = obj_data.get("payment_intent")
            payment_intent_id = str(raw_pi) if raw_pi else None

        if order_id is None:
            refund_peek: PaymentRefund | None = None
            if stripe_refund_id:
                refund_peek = self._repo.get_refund_by_stripe_refund_id_for_update(
                    stripe_refund_id
                )
            if refund_peek is None and payment_intent_id:
                refund_peek = self._repo.get_refund_by_payment_intent_for_update(
                    payment_intent_id
                )
            if refund_peek is not None:
                order_id = refund_peek.order_id
            self._session.commit()

        if order_id is None:
            return self._record_ignored_stripe_event(
                event_id=event_id,
                event_type=event_type,
                response_status="ignored",
                reason="refund_not_found",
            )

        if event_type == "charge.refunded":
            return self._process_charge_refunded_webhook(
                event_id=event_id,
                order_id=order_id,
                payment_intent_id=payment_intent_id,
            )

        need_stripe_list = False
        snapshot_refund_id: int | None = None
        snapshot_attempt_id: int | None = None
        snapshot_pi: str | None = None
        snapshot_session_id: str | None = None
        snapshot_amount = 0
        snapshot_currency = "EUR"

        try:
            self._repo.acquire_order_lock(order_id)
            if self._repo.is_stripe_event_processed(event_id):
                self._session.commit()
                return {"status": "already_processed", "event_id": event_id}

            refund = self._repo.get_refund_by_order_id_for_update(order_id)
            if refund is None:
                return self._record_ignored_stripe_event(
                    event_id=event_id,
                    event_type=event_type,
                    order_id=order_id,
                    response_status="ignored",
                    reason="refund_not_found",
                )

            if refund.mode != settings.stripe_mode:
                self._record_discrepancy(
                    source="refund",
                    reason="attempt_mode_mismatch",
                    order_id=order_id,
                    payment_attempt_id=refund.payment_attempt_id,
                    stripe_event_id=event_id,
                )
                return self._record_ignored_stripe_event(
                    event_id=event_id,
                    event_type=event_type,
                    order_id=order_id,
                    payment_attempt_id=refund.payment_attempt_id,
                    response_status="mismatched",
                    reason="attempt_mode_mismatch",
                )

            obj_status = str(obj_data.get("status") or "").lower()
            is_failed = event_type == "refund.failed" or obj_status in (
                "failed",
                "canceled",
            )
            fail_reason_text = str(
                obj_data.get("failure_reason") or obj_status or "failed"
            )
            obj_amount = _parse_optional_int(obj_data.get("amount"))
            raw_obj_cur = obj_data.get("currency")
            obj_currency = str(raw_obj_cur).upper() if raw_obj_cur else None

            is_stale_event = self._is_stale_refund_event(refund, stripe_refund_id)
            if is_stale_event and (
                is_failed
                or stripe_refund_id in (refund.superseded_stripe_refund_ids or [])
                or obj_status != "succeeded"
            ):
                self._repo.add_refund_audit_log(
                    PaymentRefundAuditLog(
                        refund_id=refund.id,
                        order_id=order_id,
                        actor="stripe-webhook",
                        action="reconcile",
                        outcome="stale_webhook_ignored",
                        stripe_refund_id=stripe_refund_id,
                        details={
                            "event_id": event_id,
                            "event_type": event_type,
                            "object_status": obj_status,
                            "current_stripe_refund_id": refund.stripe_refund_id,
                        },
                    )
                )
                logger.info(
                    "Ignored stale refund webhook event_id=%s event_type=%s stale_id=%s current_id=%s order_id=%s",
                    event_id,
                    event_type,
                    stripe_refund_id,
                    refund.stripe_refund_id,
                    order_id,
                )
                return self._commit_processed_event(
                    event_id=event_id,
                    event_type=event_type,
                    order_id=order_id,
                    payment_attempt_id=refund.payment_attempt_id,
                    response_status="stale_refund_ignored",
                )

            if refund.status == "succeeded":
                if is_failed:
                    # refund.failed след succeeded НЕ се игнорира: расхождение + критичен алерт + payment.refund_failed
                    self._record_refund_failed_after_succeeded(
                        refund,
                        stripe_refund_id=stripe_refund_id,
                        failure_reason=fail_reason_text,
                        stripe_event_id=event_id,
                        actual_amount_minor=obj_amount,
                        actual_currency=obj_currency,
                        event_type=event_type,
                    )
                    return self._commit_processed_event(
                        event_id=event_id,
                        event_type=event_type,
                        order_id=order_id,
                        payment_attempt_id=refund.payment_attempt_id,
                        response_status="discrepancy",
                    )
                return self._commit_processed_event(
                    event_id=event_id,
                    event_type=event_type,
                    order_id=order_id,
                    payment_attempt_id=refund.payment_attempt_id,
                    response_status="already_refunded",
                )

            if obj_status == "succeeded":
                if (
                    obj_amount == refund.amount_minor
                    and obj_currency == refund.currency.upper()
                ):
                    was_failed = refund.status == "failed"
                    self._finalize_refund_succeeded(
                        refund,
                        stripe_refund_id=stripe_refund_id,
                        payment_intent_id=payment_intent_id,
                        stripe_event_id=event_id,
                        late_after_failure=was_failed,
                    )
                    return self._commit_processed_event(
                        event_id=event_id,
                        event_type=event_type,
                        order_id=order_id,
                        payment_attempt_id=refund.payment_attempt_id,
                        response_status="refunded",
                    )

                # Частичен или несъвпадащ возврат -> сверяваме всички возврати в Stripe извън DB транзакция
                session_rec = self._repo.get_stripe_session_by_attempt_id_for_update(
                    refund.payment_attempt_id
                )
                snapshot_refund_id = refund.id
                snapshot_attempt_id = refund.payment_attempt_id
                snapshot_pi = (
                    refund.stripe_payment_intent_id
                    or payment_intent_id
                    or (session_rec.stripe_payment_intent_id if session_rec else None)
                )
                snapshot_session_id = (
                    session_rec.stripe_session_id if session_rec else None
                )
                snapshot_amount = refund.amount_minor
                snapshot_currency = refund.currency.upper()
                need_stripe_list = True
                self._session.commit()
            elif is_failed and refund.status != "failed":
                record_refund_failure("stripe_refund_failed")
                if stripe_refund_id and not refund.stripe_refund_id:
                    refund.stripe_refund_id = stripe_refund_id
                self._finalize_refund_failed(
                    refund,
                    reason="stripe_refund_failed",
                    error_message=f"Stripe webhook {event_type}: {fail_reason_text}",
                    stripe_event_id=event_id,
                )
                return self._commit_processed_event(
                    event_id=event_id,
                    event_type=event_type,
                    order_id=order_id,
                    payment_attempt_id=refund.payment_attempt_id,
                    response_status="failed",
                )
            else:
                if stripe_refund_id and not refund.stripe_refund_id:
                    refund.stripe_refund_id = stripe_refund_id
                return self._commit_processed_event(
                    event_id=event_id,
                    event_type=event_type,
                    order_id=order_id,
                    payment_attempt_id=refund.payment_attempt_id,
                    response_status="ignored",
                )
        except Exception:
            self._session.rollback()
            raise

        assert need_stripe_list and snapshot_refund_id is not None
        # Фаза 2: Сверка на всички refund-и в Stripe ИЗВЪН DB транзакция
        fetched_refunds: list[Any] = [obj_data]
        resolved_pi = snapshot_pi
        try:
            if resolved_pi or snapshot_session_id:
                resolved_pi, stripe_list = (
                    self._fetch_stripe_refunds_for_payment_intent(
                        payment_intent_id=snapshot_pi,
                        stripe_refund_id=stripe_refund_id,
                        stripe_session_id=snapshot_session_id,
                    )
                )
                fetched_refunds = [obj_data, *stripe_list]
        except Exception:  # noqa: BLE001
            fetched_refunds = [obj_data]

        evaluation = _evaluate_stripe_refunds(
            expected_amount_minor=snapshot_amount,
            expected_currency=snapshot_currency,
            preferred_refund_id=stripe_refund_id,
            stripe_refunds=fetched_refunds,
        )

        # Фаза 3: Запис на резултата под order lock
        try:
            self._repo.acquire_order_lock(order_id)
            if self._repo.is_stripe_event_processed(event_id):
                self._session.commit()
                return {"status": "already_processed", "event_id": event_id}

            refund = self._repo.get_refund_by_id_for_update(snapshot_refund_id)
            if refund is None:
                return self._record_ignored_stripe_event(
                    event_id=event_id,
                    event_type=event_type,
                    order_id=order_id,
                    payment_attempt_id=snapshot_attempt_id,
                    response_status="ignored",
                    reason="refund_not_found",
                )

            if resolved_pi and not refund.stripe_payment_intent_id:
                refund.stripe_payment_intent_id = resolved_pi

            if refund.status == "succeeded":
                return self._commit_processed_event(
                    event_id=event_id,
                    event_type=event_type,
                    order_id=order_id,
                    payment_attempt_id=refund.payment_attempt_id,
                    response_status="already_refunded",
                )

            if evaluation.kind == "full_succeeded":
                self._finalize_refund_succeeded(
                    refund,
                    stripe_refund_id=evaluation.stripe_refund_id or stripe_refund_id,
                    payment_intent_id=evaluation.payment_intent_id or resolved_pi,
                    stripe_event_id=event_id,
                    late_after_failure=(refund.status == "failed"),
                )
                return self._commit_processed_event(
                    event_id=event_id,
                    event_type=event_type,
                    order_id=order_id,
                    payment_attempt_id=refund.payment_attempt_id,
                    response_status="refunded",
                )

            self._record_refund_evaluation_discrepancy(
                refund, evaluation, stripe_event_id=event_id
            )
            return self._commit_processed_event(
                event_id=event_id,
                event_type=event_type,
                order_id=order_id,
                payment_attempt_id=refund.payment_attempt_id,
                response_status="discrepancy",
            )
        except Exception:
            self._session.rollback()
            raise

    def admin_inspect_refunds(
        self,
        *,
        actor: str,
        order_id: int | None = None,
        include_all: bool = False,
        now: datetime.datetime | None = None,
    ) -> list[dict[str, Any]]:
        """Режим преглед за администратор: показва незавършени, неуспешни и проблемни возврати + записва audit log."""
        ref_time = now or datetime.datetime.now(datetime.UTC)
        try:
            refunds = self._repo.list_refunds_needing_attention(
                order_id=order_id,
                include_all=include_all,
            )
            result: list[dict[str, Any]] = []
            for refund in refunds:
                discs = self._repo.list_refund_discrepancies_for_order(refund.order_id)
                age_seconds = max(
                    0,
                    int(
                        (
                            _ensure_utc(ref_time) - _ensure_utc(refund.created_at)
                        ).total_seconds()
                    ),
                )
                result.append(
                    {
                        "refund_id": refund.id,
                        "order_id": refund.order_id,
                        "payment_attempt_id": refund.payment_attempt_id,
                        "status": refund.status,
                        "amount_minor": refund.amount_minor,
                        "currency": refund.currency,
                        "retry_count": refund.retry_count,
                        "age_seconds": age_seconds,
                        "idempotency_key": refund.idempotency_key,
                        "stripe_payment_intent_id": refund.stripe_payment_intent_id,
                        "stripe_refund_id": refund.stripe_refund_id,
                        "next_retry_at": (
                            refund.next_retry_at.isoformat()
                            if refund.next_retry_at
                            else None
                        ),
                        "last_error": refund.last_error,
                        "discrepancies": [
                            {
                                "id": d.id,
                                "reason": d.reason,
                                "expected_amount_minor": d.expected_amount_minor,
                                "actual_amount_minor": d.actual_amount_minor,
                                "expected_currency": d.expected_currency,
                                "actual_currency": d.actual_currency,
                                "details": d.details,
                                "created_at": d.created_at.isoformat(),
                            }
                            for d in discs
                        ],
                    }
                )
            self._repo.add_refund_audit_log(
                PaymentRefundAuditLog(
                    refund_id=result[0]["refund_id"] if len(result) == 1 else None,
                    order_id=order_id,
                    actor=actor[:128],
                    action="inspect",
                    outcome=f"found_{len(result)}",
                    details={"include_all": include_all, "count": len(result)},
                    created_at=ref_time,
                )
            )
            self._session.commit()
            logger.info(
                "Admin refund inspect actor=%s order_id=%s include_all=%s count=%s",
                actor,
                order_id,
                include_all,
                len(result),
            )
            return result
        except Exception:
            self._session.rollback()
            raise

    def admin_retry_refund(
        self,
        *,
        order_id: int,
        actor: str,
        reason: str | None = None,
        now: datetime.datetime | None = None,
    ) -> dict[str, Any]:
        """Ръчен повтор за администратор: винаги сверява със Stripe преди create_refund и записва audit log."""
        ref_time = now or datetime.datetime.now(datetime.UTC)
        # Фаза 1: Проверка и снимка
        try:
            self._repo.acquire_order_lock(order_id)
            refund = self._repo.get_refund_by_order_id_for_update(order_id)
            if refund is None:
                self._repo.add_refund_audit_log(
                    PaymentRefundAuditLog(
                        refund_id=None,
                        order_id=order_id,
                        actor=actor[:128],
                        action="retry",
                        outcome="not_found",
                        details={"reason": reason},
                        created_at=ref_time,
                    )
                )
                self._session.commit()
                return {
                    "order_id": order_id,
                    "refund_id": None,
                    "outcome": "not_found",
                    "status": None,
                    "stripe_refund_id": None,
                }

            latest_failed_after_succeeded_at = (
                self._repo.get_latest_failed_after_succeeded_at(order_id)
            )
            has_unresolved_failed_after_succeeded = (
                latest_failed_after_succeeded_at is not None
                and (
                    refund.completed_at is None
                    or _ensure_utc(refund.completed_at)
                    <= _ensure_utc(latest_failed_after_succeeded_at)
                )
            )
            if (
                refund.status == "succeeded"
                and not has_unresolved_failed_after_succeeded
            ):
                self._repo.add_refund_audit_log(
                    PaymentRefundAuditLog(
                        refund_id=refund.id,
                        order_id=order_id,
                        actor=actor[:128],
                        action="retry",
                        outcome="already_succeeded",
                        stripe_refund_id=refund.stripe_refund_id,
                        details={"reason": reason},
                        created_at=ref_time,
                    )
                )
                self._session.commit()
                return {
                    "order_id": order_id,
                    "refund_id": refund.id,
                    "outcome": "already_succeeded",
                    "status": refund.status,
                    "stripe_refund_id": refund.stripe_refund_id,
                }

            session_rec = self._repo.get_stripe_session_by_attempt_id_for_update(
                refund.payment_attempt_id
            )
            snapshot_refund_id = refund.id
            snapshot_attempt_id = refund.payment_attempt_id
            snapshot_status = refund.status
            snapshot_idempotency_key = refund.idempotency_key
            snapshot_stripe_refund_id = refund.stripe_refund_id
            snapshot_superseded_ids = frozenset(
                refund.superseded_stripe_refund_ids or []
            )
            snapshot_pi = refund.stripe_payment_intent_id or (
                session_rec.stripe_payment_intent_id if session_rec else None
            )
            snapshot_session_id = session_rec.stripe_session_id if session_rec else None
            snapshot_amount = refund.amount_minor
            snapshot_currency = refund.currency.upper()
            prior_manual_retries = self._repo.count_manual_refund_retries(refund.id)
            self._session.commit()
        except Exception:
            self._session.rollback()
            raise

        # Фаза 2: Задължителна сверка със Stripe ИЗВЪН DB транзакция
        resolved_pi = snapshot_pi
        evaluation: _StripeRefundsEvaluation | None = None
        used_idempotency_key: str | None = None
        created_new_refund = False
        attempted_new_create = False
        newly_superseded_ids: list[str] = []
        failure_kind: str | None = None
        failure_msg = ""

        try:
            resolved_pi, existing_refunds = (
                self._fetch_stripe_refunds_for_payment_intent(
                    payment_intent_id=snapshot_pi,
                    stripe_refund_id=snapshot_stripe_refund_id,
                    stripe_session_id=snapshot_session_id,
                )
            )
            evaluation = _evaluate_stripe_refunds(
                expected_amount_minor=snapshot_amount,
                expected_currency=snapshot_currency,
                preferred_refund_id=snapshot_stripe_refund_id,
                stripe_refunds=existing_refunds,
                ignored_failed_refund_ids=snapshot_superseded_ids,
            )

            if evaluation.kind in ("none", "failed"):
                if not resolved_pi:
                    raise stripe.InvalidRequestError(
                        "Missing payment_intent for manual refund retry",
                        param="payment_intent",
                    )
                if evaluation.kind == "failed":
                    for candidate_old in (
                        snapshot_stripe_refund_id,
                        evaluation.stripe_refund_id,
                    ):
                        if candidate_old and candidate_old not in newly_superseded_ids:
                            newly_superseded_ids.append(candidate_old)
                if evaluation.kind == "none" and not snapshot_superseded_ids:
                    used_idempotency_key = snapshot_idempotency_key
                else:
                    base_key = snapshot_idempotency_key.split("_manual_", 1)[0]
                    used_idempotency_key = (
                        f"{base_key}_manual_{prior_manual_retries + 1}"
                    )
                attempted_new_create = True
                try:
                    created = self._stripe_client.create_refund(
                        payment_intent=resolved_pi,
                        amount=snapshot_amount,
                        idempotency_key=used_idempotency_key,
                        metadata={
                            "order_id": str(order_id),
                            "payment_attempt_id": str(snapshot_attempt_id),
                            "manual_retry_actor": actor[:64],
                        },
                    )
                    created_new_refund = True
                    evaluation = _evaluate_stripe_refunds(
                        expected_amount_minor=snapshot_amount,
                        expected_currency=snapshot_currency,
                        preferred_refund_id=None,
                        stripe_refunds=[created],
                        ignored_failed_refund_ids=(
                            snapshot_superseded_ids | frozenset(newly_superseded_ids)
                        ),
                    )
                except Exception as create_exc:
                    if _is_charge_already_refunded_error(create_exc):
                        refreshed = self._stripe_client.list_refunds(
                            payment_intent=resolved_pi
                        )
                        evaluation = _evaluate_stripe_refunds(
                            expected_amount_minor=snapshot_amount,
                            expected_currency=snapshot_currency,
                            preferred_refund_id=None,
                            stripe_refunds=refreshed,
                            ignored_failed_refund_ids=(
                                snapshot_superseded_ids
                                | frozenset(newly_superseded_ids)
                            ),
                        )
                    else:
                        raise
        except Exception as exc:  # noqa: BLE001
            failure_kind, _retryable, failure_msg = self._classify_refund_exception(exc)

        # Фаза 3: Запис на резултата и audit log под order lock
        done_time = now or datetime.datetime.now(datetime.UTC)
        try:
            self._repo.acquire_order_lock(order_id)
            refund = self._repo.get_refund_by_id_for_update(snapshot_refund_id)
            assert refund is not None
            if resolved_pi and not refund.stripe_payment_intent_id:
                refund.stripe_payment_intent_id = resolved_pi

            for old_id in newly_superseded_ids:
                self._mark_stripe_refund_superseded(refund, old_id)

            outcome = "blocked_discrepancy"
            if failure_kind is not None:
                record_refund_failure(failure_kind)
                refund.last_error = failure_msg[:1000]
                refund.retry_count += 1
                refund.updated_at = done_time
                if attempted_new_create:
                    if snapshot_stripe_refund_id:
                        self._mark_stripe_refund_superseded(
                            refund, snapshot_stripe_refund_id
                        )
                    refund.stripe_refund_id = None
                    if used_idempotency_key:
                        refund.idempotency_key = used_idempotency_key
                    refund.status = "pending_confirmation"
                    refund.completed_at = None
                    refund.next_retry_at = done_time + datetime.timedelta(
                        seconds=self._compute_refund_backoff_seconds(refund.retry_count)
                    )
                elif refund.status != "succeeded":
                    refund.status = "pending_confirmation"
                    refund.next_retry_at = done_time + datetime.timedelta(
                        seconds=self._compute_refund_backoff_seconds(refund.retry_count)
                    )
                outcome = "retry_failed"
            else:
                assert evaluation is not None
                if created_new_refund:
                    if used_idempotency_key:
                        refund.idempotency_key = used_idempotency_key
                    if evaluation.stripe_refund_id:
                        if (
                            snapshot_stripe_refund_id
                            and snapshot_stripe_refund_id != evaluation.stripe_refund_id
                        ):
                            self._mark_stripe_refund_superseded(
                                refund, snapshot_stripe_refund_id
                            )
                        refund.stripe_refund_id = evaluation.stripe_refund_id
                elif evaluation.stripe_refund_id and evaluation.kind in (
                    "full_succeeded",
                    "pending",
                ):
                    if (
                        refund.stripe_refund_id
                        and refund.stripe_refund_id != evaluation.stripe_refund_id
                    ):
                        self._mark_stripe_refund_superseded(
                            refund, refund.stripe_refund_id
                        )
                    refund.stripe_refund_id = evaluation.stripe_refund_id
                elif evaluation.stripe_refund_id and not refund.stripe_refund_id:
                    refund.stripe_refund_id = evaluation.stripe_refund_id

                if evaluation.kind == "full_succeeded":
                    if created_new_refund:
                        outcome = "created_refund"
                    else:
                        outcome = "synced_succeeded"
                    self._finalize_refund_succeeded(
                        refund,
                        stripe_refund_id=evaluation.stripe_refund_id,
                        payment_intent_id=evaluation.payment_intent_id or resolved_pi,
                        now=done_time,
                        late_after_failure=(snapshot_status == "failed"),
                        emit_outbox=(snapshot_status != "succeeded"),
                    )
                elif evaluation.kind == "pending":
                    refund.status = "pending_confirmation"
                    refund.completed_at = None
                    refund.last_error = None
                    refund.updated_at = done_time
                    refund.next_retry_at = done_time + datetime.timedelta(
                        seconds=self._compute_refund_backoff_seconds(1)
                    )
                    outcome = "retry_pending" if created_new_refund else "still_pending"
                elif evaluation.kind in (
                    "partial_succeeded",
                    "over_refunded",
                    "currency_mismatch",
                    "amount_mismatch",
                ):
                    self._record_refund_evaluation_discrepancy(refund, evaluation)
                    outcome = "blocked_discrepancy"
                elif evaluation.kind == "failed":
                    outcome = "stripe_failed"
                    refund.status = "failed"
                    refund.last_error = (
                        f"Stripe refund failed: {evaluation.failure_reason or 'failed'}"
                    )[:1000]
                    refund.updated_at = done_time
                else:
                    outcome = "no_refund_created"

            self._repo.add_refund_audit_log(
                PaymentRefundAuditLog(
                    refund_id=refund.id,
                    order_id=order_id,
                    actor=actor[:128],
                    action="retry",
                    outcome=outcome,
                    stripe_refund_id=refund.stripe_refund_id,
                    details={
                        "reason": reason,
                        "previous_status": snapshot_status,
                        "previous_stripe_refund_id": snapshot_stripe_refund_id,
                        "previous_idempotency_key": snapshot_idempotency_key,
                        "superseded_stripe_refund_ids": list(
                            refund.superseded_stripe_refund_ids or []
                        ),
                        "created_new_refund": created_new_refund,
                        "used_idempotency_key": used_idempotency_key,
                        "error": failure_msg[:300] if failure_msg else None,
                    },
                    created_at=done_time,
                )
            )
            result_payload = {
                "order_id": order_id,
                "refund_id": refund.id,
                "outcome": outcome,
                "status": refund.status,
                "stripe_refund_id": refund.stripe_refund_id,
                "created_new_refund": created_new_refund,
            }
            self._session.commit()
            logger.info(
                "Admin refund retry actor=%s order_id=%s refund_id=%s outcome=%s created_new=%s",
                actor,
                order_id,
                refund.id,
                outcome,
                created_new_refund,
            )
            return result_payload
        except Exception:
            self._session.rollback()
            raise

    def reconcile_unresolved_payments(
        self, now: datetime.datetime | None = None
    ) -> dict[str, int]:
        """Сверява всички незавършени платежни опити, прекъснати отмени и refund заявки в Payments."""
        current_time = now or datetime.datetime.now(datetime.UTC)
        interrupted_order_ids = self._repo.list_transient_order_closure_ids()
        attempt_ids = self._repo.list_unresolved_attempt_ids()
        stats = {
            "checked": 0,
            "expired": 0,
            "paid": 0,
            "deferred": 0,
            "skipped": 0,
        }
        reconciled_closure_orders: set[int] = set()
        for order_id in interrupted_order_ids:
            reconciled_closure_orders.add(order_id)
            stats["checked"] += 1
            try:
                res = self.reconcile_interrupted_closure(order_id, current_time)
                if res in stats:
                    stats[res] += 1
            except Exception:  # noqa: BLE001
                stats["deferred"] += 1

        for attempt_id in attempt_ids:
            peek = self._session.get(PaymentAttempt, attempt_id)
            if peek is not None and peek.order_id in reconciled_closure_orders:
                continue
            stats["checked"] += 1
            try:
                res = self.reconcile_single_attempt(attempt_id, current_time)
                if res in stats:
                    stats[res] += 1
            except Exception:  # noqa: BLE001
                stats["deferred"] += 1

        refund_stats = self.process_pending_refunds(now=current_time)
        stats["checked"] += refund_stats["checked"]
        stats["deferred"] += (
            refund_stats["deferred"]
            + refund_stats["pending_confirmation"]
            + refund_stats["retry_scheduled"]
        )
        return stats


def _ensure_utc(dt: datetime.datetime) -> datetime.datetime:
    if dt.tzinfo is None:
        return dt.replace(tzinfo=datetime.UTC)
    return dt.astimezone(datetime.UTC)


def _read_session_field(obj: Any, key: str, default: Any = None) -> Any:
    if obj is None:
        return default
    if isinstance(obj, dict):
        return obj.get(key, default)
    if hasattr(obj, "to_dict") and callable(obj.to_dict):
        as_dict = obj.to_dict()
        if isinstance(as_dict, dict):
            return as_dict.get(key, default)
    return getattr(obj, key, default)


def _parse_optional_int(raw: Any) -> int | None:
    if raw is None or isinstance(raw, bool):
        return None
    try:
        return int(raw)
    except (TypeError, ValueError):
        return None
