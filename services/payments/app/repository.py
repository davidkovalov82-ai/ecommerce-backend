"""PostgreSQL заявки на Payments сервиса (без бизнес комити — транзакциите се управляват в service слоя)."""

import datetime
from collections.abc import Sequence
from typing import Any

from sqlalchemy import and_, delete, exists, func, or_, select, text
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.orm import Session

from app.logging_config import get_request_id
from app.models import (
    PaymentAttempt,
    PaymentDiscrepancy,
    PaymentOrderClosure,
    PaymentOutboxEvent,
    PaymentRefund,
    PaymentRefundAuditLog,
    StripeCheckoutSession,
    StripeProcessedEvent,
)

UNRESOLVED_BLOCKING_REFUND_DISCREPANCY_REASONS = (
    "partial_succeeded",
    "partial_refund_amount_mismatch",
    "over_refunded",
    "amount_mismatch",
    "currency_mismatch",
    "refund_amount_mismatch",
    "refund_currency_mismatch",
    "mode_mismatch",
    "attempt_mode_mismatch",
)

HISTORICAL_NON_BLOCKING_REFUND_DISCREPANCY_REASONS = (
    "stripe_refund_failed",
    "late_refund_succeeded_after_failure",
    "idempotency_window_expired",
)


class PaymentRepository:
    """Достъп до таблиците на Payments БД."""

    def __init__(self, session: Session) -> None:
        self._session = session

    def acquire_order_lock(self, order_id: int) -> None:
        """Кратко транзакционно advisory заключване по order_id (без таблица orders в Payments БД)."""
        self._session.execute(
            text("SELECT pg_advisory_xact_lock(:lock_key)"),
            {"lock_key": int(order_id)},
        )

    def add_attempt(self, attempt: PaymentAttempt) -> PaymentAttempt:
        self._session.add(attempt)
        return attempt

    def add_stripe_session(
        self, session_record: StripeCheckoutSession
    ) -> StripeCheckoutSession:
        self._session.add(session_record)
        return session_record

    def get_attempt_by_id_for_update(self, attempt_id: int) -> PaymentAttempt | None:
        stmt = (
            select(PaymentAttempt)
            .where(PaymentAttempt.id == attempt_id)
            .with_for_update()
            .execution_options(populate_existing=True)
        )
        return self._session.scalars(stmt).first()

    def get_attempt_by_order_and_key_for_update(
        self, order_id: int, attempt_key: str
    ) -> PaymentAttempt | None:
        stmt = (
            select(PaymentAttempt)
            .where(
                PaymentAttempt.order_id == order_id,
                PaymentAttempt.attempt_key == attempt_key,
            )
            .with_for_update()
            .execution_options(populate_existing=True)
        )
        return self._session.scalars(stmt).first()

    def get_active_attempt_by_order_for_update(
        self, order_id: int
    ) -> PaymentAttempt | None:
        stmt = (
            select(PaymentAttempt)
            .where(
                PaymentAttempt.order_id == order_id,
                PaymentAttempt.status.in_(
                    ["initiated", "open", "processing", "cancelling"]
                ),
            )
            .order_by(PaymentAttempt.id.desc())
            .with_for_update()
            .execution_options(populate_existing=True)
        )
        return self._session.scalars(stmt).first()

    def get_succeeded_attempt_by_order_for_update(
        self, order_id: int
    ) -> PaymentAttempt | None:
        stmt = (
            select(PaymentAttempt)
            .where(
                PaymentAttempt.order_id == order_id,
                PaymentAttempt.status == "succeeded",
            )
            .with_for_update()
            .execution_options(populate_existing=True)
        )
        return self._session.scalars(stmt).first()

    def get_latest_attempt_by_order_for_update(
        self, order_id: int
    ) -> PaymentAttempt | None:
        stmt = (
            select(PaymentAttempt)
            .where(PaymentAttempt.order_id == order_id)
            .order_by(PaymentAttempt.id.desc())
            .with_for_update()
            .execution_options(populate_existing=True)
        )
        return self._session.scalars(stmt).first()

    def get_stripe_session_by_id_for_update(
        self, session_db_id: int
    ) -> StripeCheckoutSession | None:
        stmt = (
            select(StripeCheckoutSession)
            .where(StripeCheckoutSession.id == session_db_id)
            .with_for_update()
            .execution_options(populate_existing=True)
        )
        return self._session.scalars(stmt).first()

    def get_stripe_session_by_attempt_id_for_update(
        self, payment_attempt_id: int
    ) -> StripeCheckoutSession | None:
        stmt = (
            select(StripeCheckoutSession)
            .where(StripeCheckoutSession.payment_attempt_id == payment_attempt_id)
            .with_for_update()
            .execution_options(populate_existing=True)
        )
        return self._session.scalars(stmt).first()

    def get_stripe_session_by_stripe_id(
        self, stripe_session_id: str
    ) -> StripeCheckoutSession | None:
        stmt = select(StripeCheckoutSession).where(
            StripeCheckoutSession.stripe_session_id == stripe_session_id
        )
        return self._session.scalars(stmt).first()

    def get_stripe_session_by_stripe_id_for_update(
        self, stripe_session_id: str
    ) -> StripeCheckoutSession | None:
        stmt = (
            select(StripeCheckoutSession)
            .where(StripeCheckoutSession.stripe_session_id == stripe_session_id)
            .with_for_update()
            .execution_options(populate_existing=True)
        )
        return self._session.scalars(stmt).first()

    def get_latest_stripe_session_by_order_for_update(
        self, order_id: int
    ) -> StripeCheckoutSession | None:
        stmt = (
            select(StripeCheckoutSession)
            .where(StripeCheckoutSession.order_id == order_id)
            .order_by(StripeCheckoutSession.id.desc())
            .with_for_update()
            .execution_options(populate_existing=True)
        )
        return self._session.scalars(stmt).first()

    def is_stripe_event_processed(self, stripe_event_id: str) -> bool:
        stmt = select(
            select(StripeProcessedEvent)
            .where(StripeProcessedEvent.stripe_event_id == stripe_event_id)
            .exists()
        )
        return bool(self._session.scalar(stmt))

    def record_stripe_event(
        self, event_record: StripeProcessedEvent
    ) -> StripeProcessedEvent:
        self._session.add(event_record)
        return event_record

    def record_outbox_event_idempotent(
        self,
        *,
        event_id: str,
        payment_attempt_id: int | None,
        order_id: int,
        event_type: str,
        payload: dict[str, Any],
        occurred_at: datetime.datetime,
        request_id: str | None = None,
    ) -> int | None:
        """Записва outbox събитие за опита или поръчковото закритие идемпотентно."""
        resolved_request_id = request_id if request_id is not None else get_request_id()
        stmt = pg_insert(PaymentOutboxEvent).values(
            event_id=event_id,
            event_version=1,
            payment_attempt_id=payment_attempt_id,
            order_id=order_id,
            event_type=event_type,
            request_id=resolved_request_id,
            payload=payload,
            status="pending",
            occurred_at=occurred_at,
        )
        if payment_attempt_id is not None:
            stmt = stmt.on_conflict_do_nothing(
                index_elements=["payment_attempt_id", "event_type"]
            )
        else:
            stmt = stmt.on_conflict_do_nothing(
                index_elements=["order_id", "event_type"],
                index_where=text("payment_attempt_id IS NULL"),
            )
        return self._session.execute(
            stmt.returning(PaymentOutboxEvent.id)
        ).scalar_one_or_none()

    def list_pending_outbox_events(
        self, limit: int = 50
    ) -> Sequence[PaymentOutboxEvent]:
        stmt = (
            select(PaymentOutboxEvent)
            .where(PaymentOutboxEvent.status == "pending")
            .order_by(PaymentOutboxEvent.created_at.asc(), PaymentOutboxEvent.id.asc())
            .limit(limit)
        )
        return self._session.scalars(stmt).all()

    def get_outbox_backlog_stats(self) -> tuple[int, float]:
        """Возвращает (pending_count, oldest_age_seconds) для таблицы payment_outbox_events."""
        stmt = select(
            func.count(PaymentOutboxEvent.id),
            func.min(PaymentOutboxEvent.created_at),
        ).where(PaymentOutboxEvent.status == "pending")
        count, oldest_dt = self._session.execute(stmt).one()
        pending_count = int(count or 0)
        if pending_count == 0 or oldest_dt is None:
            return (0, 0.0)
        if oldest_dt.tzinfo is None:
            oldest_dt = oldest_dt.replace(tzinfo=datetime.UTC)
        age_seconds = max(
            0.0,
            (datetime.datetime.now(datetime.UTC) - oldest_dt).total_seconds(),
        )
        return (pending_count, age_seconds)

    def get_outbox_event_by_id_for_update(
        self, outbox_id: int
    ) -> PaymentOutboxEvent | None:
        stmt = (
            select(PaymentOutboxEvent)
            .where(PaymentOutboxEvent.id == outbox_id)
            .with_for_update()
        )
        return self._session.scalars(stmt).first()

    def list_unresolved_attempt_ids(self) -> Sequence[int]:
        stmt = (
            select(PaymentAttempt.id)
            .where(
                PaymentAttempt.status.in_(
                    ["initiated", "open", "processing", "cancelling"]
                )
            )
            .order_by(PaymentAttempt.id.asc())
        )
        return self._session.scalars(stmt).all()

    def list_transient_order_closure_ids(self) -> Sequence[int]:
        """Връща всички поръчки с прекъснато временно затваряне (cancelling/expiring)."""
        stmt = (
            select(PaymentOrderClosure.order_id)
            .where(PaymentOrderClosure.status.in_(["cancelling", "expiring"]))
            .order_by(PaymentOrderClosure.order_id.asc())
        )
        return self._session.scalars(stmt).all()

    def get_order_closure_for_update(self, order_id: int) -> PaymentOrderClosure | None:
        stmt = (
            select(PaymentOrderClosure)
            .where(PaymentOrderClosure.order_id == order_id)
            .with_for_update()
            .execution_options(populate_existing=True)
        )
        return self._session.scalars(stmt).first()

    def record_order_closure_idempotent(
        self, *, order_id: int, status: str, reason: str
    ) -> None:
        stmt = (
            pg_insert(PaymentOrderClosure)
            .values(order_id=order_id, status=status, reason=reason)
            .on_conflict_do_nothing(index_elements=["order_id"])
        )
        self._session.execute(stmt)

    def upsert_transient_order_closure(
        self, *, order_id: int, status: str, reason: str
    ) -> None:
        """Записва или обновява временно затваряне (cancelling/expiring), без да презаписва финално."""
        now = datetime.datetime.now(datetime.UTC)
        stmt = (
            pg_insert(PaymentOrderClosure)
            .values(order_id=order_id, status=status, reason=reason, closed_at=now)
            .on_conflict_do_update(
                index_elements=["order_id"],
                set_={"status": status, "reason": reason, "closed_at": now},
                where=PaymentOrderClosure.status.in_(["cancelling", "expiring"]),
            )
        )
        self._session.execute(stmt)

    def finalize_order_closure(
        self, *, order_id: int, status: str, reason: str
    ) -> None:
        """Повишава временното затваряне (cancelling/expiring) до окончателно (cancelled/expired)."""
        now = datetime.datetime.now(datetime.UTC)
        stmt = (
            pg_insert(PaymentOrderClosure)
            .values(order_id=order_id, status=status, reason=reason, closed_at=now)
            .on_conflict_do_update(
                index_elements=["order_id"],
                set_={"status": status, "reason": reason, "closed_at": now},
                where=PaymentOrderClosure.status.in_(["cancelling", "expiring"]),
            )
        )
        self._session.execute(stmt)

    def clear_transient_order_closure(self, order_id: int) -> None:
        """Премахва само временното затваряне (cancelling/expiring) при неуспешна отмяна или победа на плащането."""
        stmt = delete(PaymentOrderClosure).where(
            PaymentOrderClosure.order_id == order_id,
            PaymentOrderClosure.status.in_(["cancelling", "expiring"]),
        )
        self._session.execute(stmt)

    def has_discrepancy(
        self,
        *,
        payment_attempt_id: int,
        reason: str,
        source: str | None = None,
    ) -> bool:
        """Проверява дали вече съществува диагностично разхождение за този опит и причина."""
        conditions = [
            PaymentDiscrepancy.payment_attempt_id == payment_attempt_id,
            PaymentDiscrepancy.reason == reason,
        ]
        if source is not None:
            conditions.append(PaymentDiscrepancy.source == source)
        stmt = select(exists().where(*conditions))
        return bool(self._session.scalar(stmt))

    def record_discrepancy(self, discrepancy: PaymentDiscrepancy) -> PaymentDiscrepancy:
        self._session.add(discrepancy)
        return discrepancy

    def add_refund(self, refund: PaymentRefund) -> PaymentRefund:
        self._session.add(refund)
        return refund

    def get_refund_by_order_id_for_update(self, order_id: int) -> PaymentRefund | None:
        stmt = (
            select(PaymentRefund)
            .where(PaymentRefund.order_id == order_id)
            .with_for_update()
            .execution_options(populate_existing=True)
        )
        return self._session.scalars(stmt).first()

    def get_refund_by_id_for_update(self, refund_id: int) -> PaymentRefund | None:
        stmt = (
            select(PaymentRefund)
            .where(PaymentRefund.id == refund_id)
            .with_for_update()
            .execution_options(populate_existing=True)
        )
        return self._session.scalars(stmt).first()

    def get_refund_by_stripe_refund_id_for_update(
        self, stripe_refund_id: str
    ) -> PaymentRefund | None:
        stmt = (
            select(PaymentRefund)
            .where(PaymentRefund.stripe_refund_id == stripe_refund_id)
            .with_for_update()
            .execution_options(populate_existing=True)
        )
        return self._session.scalars(stmt).first()

    def get_refund_by_payment_intent_for_update(
        self, payment_intent_id: str
    ) -> PaymentRefund | None:
        stmt = (
            select(PaymentRefund)
            .where(PaymentRefund.stripe_payment_intent_id == payment_intent_id)
            .with_for_update()
            .execution_options(populate_existing=True)
        )
        return self._session.scalars(stmt).first()

    def list_due_refund_ids(
        self,
        now: datetime.datetime,
        limit: int = 50,
    ) -> Sequence[int]:
        stmt = (
            select(PaymentRefund.id)
            .where(
                PaymentRefund.status.in_(
                    ["pending", "submitting", "pending_confirmation"]
                ),
                PaymentRefund.next_retry_at <= now,
            )
            .order_by(PaymentRefund.next_retry_at.asc(), PaymentRefund.id.asc())
            .limit(limit)
        )
        return self._session.scalars(stmt).all()

    def has_refund_discrepancy(
        self,
        *,
        order_id: int,
        reason: str,
    ) -> bool:
        stmt = select(
            exists().where(
                PaymentDiscrepancy.order_id == order_id,
                PaymentDiscrepancy.source == "refund",
                PaymentDiscrepancy.reason == reason,
            )
        )
        return bool(self._session.scalar(stmt))

    def get_incomplete_refund_backlog_stats(
        self,
        now: datetime.datetime | None = None,
    ) -> tuple[int, float]:
        """Возвращает (incomplete_count, oldest_age_seconds) для незавершённых возвратов."""
        stmt = select(
            func.count(PaymentRefund.id),
            func.min(PaymentRefund.created_at),
        ).where(
            PaymentRefund.status.in_(["pending", "submitting", "pending_confirmation"])
        )
        count, oldest_dt = self._session.execute(stmt).one()
        incomplete_count = int(count or 0)
        if incomplete_count == 0 or oldest_dt is None:
            return (0, 0.0)
        if oldest_dt.tzinfo is None:
            oldest_dt = oldest_dt.replace(tzinfo=datetime.UTC)
        ref = now or datetime.datetime.now(datetime.UTC)
        if ref.tzinfo is None:
            ref = ref.replace(tzinfo=datetime.UTC)
        age_seconds = max(0.0, (ref - oldest_dt).total_seconds())
        return (incomplete_count, age_seconds)

    def get_latest_failed_after_succeeded_at(
        self, order_id: int
    ) -> datetime.datetime | None:
        stmt = select(func.max(PaymentDiscrepancy.created_at)).where(
            PaymentDiscrepancy.order_id == order_id,
            PaymentDiscrepancy.source == "refund",
            PaymentDiscrepancy.reason == "refund_failed_after_succeeded",
        )
        return self._session.scalar(stmt)

    def get_unresolved_failed_refund_count(self) -> int:
        """Количество возвратов со статусом failed или refund_failed_after_succeeded без последующего успеха."""
        unresolved_after_success = exists().where(
            PaymentDiscrepancy.order_id == PaymentRefund.order_id,
            PaymentDiscrepancy.source == "refund",
            PaymentDiscrepancy.reason == "refund_failed_after_succeeded",
            or_(
                PaymentRefund.status != "succeeded",
                PaymentRefund.completed_at.is_(None),
                PaymentRefund.completed_at <= PaymentDiscrepancy.created_at,
            ),
        )
        stmt = select(func.count(PaymentRefund.id)).where(
            or_(PaymentRefund.status == "failed", unresolved_after_success)
        )
        return int(self._session.scalar(stmt) or 0)

    def get_refund_backlog_stats(
        self,
        now: datetime.datetime | None = None,
    ) -> tuple[int, float, int]:
        """Возвращает (incomplete_count, oldest_age_seconds, unresolved_failed_count)."""
        incomplete_count, oldest_age_seconds = self.get_incomplete_refund_backlog_stats(
            now=now
        )
        unresolved_failed_count = self.get_unresolved_failed_refund_count()
        return (incomplete_count, oldest_age_seconds, unresolved_failed_count)

    def list_refunds_needing_attention(
        self,
        *,
        order_id: int | None = None,
        include_all: bool = False,
    ) -> Sequence[PaymentRefund]:
        stmt = select(PaymentRefund)
        if order_id is not None:
            stmt = stmt.where(PaymentRefund.order_id == order_id)
        elif not include_all:
            has_unresolved_disc = exists().where(
                PaymentDiscrepancy.order_id == PaymentRefund.order_id,
                PaymentDiscrepancy.source == "refund",
                or_(
                    PaymentDiscrepancy.reason.in_(
                        UNRESOLVED_BLOCKING_REFUND_DISCREPANCY_REASONS
                    ),
                    and_(
                        PaymentDiscrepancy.reason.not_in(
                            HISTORICAL_NON_BLOCKING_REFUND_DISCREPANCY_REASONS
                        ),
                        or_(
                            PaymentRefund.completed_at.is_(None),
                            PaymentRefund.completed_at <= PaymentDiscrepancy.created_at,
                        ),
                    ),
                ),
            )
            stmt = stmt.where(
                or_(
                    PaymentRefund.status.in_(
                        ["pending", "submitting", "pending_confirmation", "failed"]
                    ),
                    has_unresolved_disc,
                )
            )
        stmt = stmt.order_by(PaymentRefund.created_at.asc(), PaymentRefund.id.asc())
        return self._session.scalars(stmt).all()

    def list_refund_discrepancies_for_order(
        self, order_id: int
    ) -> Sequence[PaymentDiscrepancy]:
        stmt = (
            select(PaymentDiscrepancy)
            .where(
                PaymentDiscrepancy.order_id == order_id,
                PaymentDiscrepancy.source == "refund",
            )
            .order_by(PaymentDiscrepancy.created_at.asc(), PaymentDiscrepancy.id.asc())
        )
        return self._session.scalars(stmt).all()

    def add_refund_audit_log(self, log: PaymentRefundAuditLog) -> PaymentRefundAuditLog:
        self._session.add(log)
        return log

    def count_manual_refund_retries(self, refund_id: int) -> int:
        stmt = select(func.count(PaymentRefundAuditLog.id)).where(
            PaymentRefundAuditLog.refund_id == refund_id,
            PaymentRefundAuditLog.action == "retry",
            PaymentRefundAuditLog.outcome.in_(
                ["created_refund", "retry_failed", "retry_pending", "succeeded"]
            ),
        )
        return int(self._session.scalar(stmt) or 0)

    def list_refund_audit_logs(
        self,
        *,
        order_id: int | None = None,
        limit: int = 50,
    ) -> Sequence[PaymentRefundAuditLog]:
        stmt = select(PaymentRefundAuditLog)
        if order_id is not None:
            stmt = stmt.where(PaymentRefundAuditLog.order_id == order_id)
        stmt = stmt.order_by(PaymentRefundAuditLog.id.desc()).limit(limit)
        return self._session.scalars(stmt).all()

    def sync_sequences(self) -> None:
        """Синхронизира PostgreSQL sequence броячите след пренос на исторически данни."""
        for table in (
            "payment_attempts",
            "stripe_checkout_sessions",
            "stripe_processed_events",
            "payment_outbox_events",
            "payment_discrepancies",
            "payment_refunds",
            "payment_refund_audit_logs",
        ):
            self._session.execute(
                text(
                    f"SELECT setval(pg_get_serial_sequence('{table}', 'id'), "
                    f"coalesce(max(id), 1), max(id) IS NOT NULL) FROM {table};"
                )
            )

    def count_records(self) -> dict[str, int]:
        return {
            table_name: int(
                self._session.scalar(select(func.count()).select_from(model)) or 0
            )
            for table_name, model in (
                ("payment_attempts", PaymentAttempt),
                ("stripe_checkout_sessions", StripeCheckoutSession),
                ("stripe_processed_events", StripeProcessedEvent),
                ("payment_outbox_events", PaymentOutboxEvent),
                ("payment_discrepancies", PaymentDiscrepancy),
                ("payment_refunds", PaymentRefund),
                ("payment_refund_audit_logs", PaymentRefundAuditLog),
            )
        }
