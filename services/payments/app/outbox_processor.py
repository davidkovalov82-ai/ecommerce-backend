"""Процесор за публикуване на чакащи outbox събития на Payments към RabbitMQ."""

import datetime
import logging
from collections.abc import Callable
from typing import Any

from sqlalchemy.orm import Session

from app.config import get_worker_settings
from app.logging_config import request_id_context
from app.metrics import record_worker_event
from app.publisher import EventPublisher, RabbitMQEventPublisher
from app.repository import PaymentRepository
from app.service import PaymentService
from app.stripe_client import StripeClient

logger = logging.getLogger(__name__)


class OutboxProcessor:
    """Публикува чакащите payment_outbox_events без задържане на DB заключване при I/O."""

    def __init__(
        self,
        session_factory: Callable[[], Session],
        publisher: EventPublisher | None = None,
        stripe_client: StripeClient | None = None,
    ) -> None:
        self._session_factory = session_factory
        self._publisher = publisher or RabbitMQEventPublisher()
        self._stripe_client = stripe_client

    def _resolve_stripe_client(self) -> StripeClient:
        if self._stripe_client is not None:
            return self._stripe_client
        cfg = get_worker_settings()
        return StripeClient(
            api_key=cfg.stripe_secret_key,
            api_base=cfg.stripe_api_base,
            timeout_seconds=cfg.stripe_timeout_seconds,
            mode=cfg.stripe_mode,
        )

    def _process_pending_refunds(self, limit: int = 50) -> None:
        try:
            with self._session_factory() as session:
                cfg = get_worker_settings()
                service = PaymentService(
                    repository=PaymentRepository(session),
                    session=session,
                    stripe_client=self._resolve_stripe_client(),
                    refund_retry_delay_seconds=cfg.refund_retry_delay_seconds,
                    refund_retry_max_delay_seconds=cfg.refund_retry_max_delay_seconds,
                    refund_retry_window_seconds=cfg.refund_retry_window_seconds,
                    stripe_idempotency_window_seconds=cfg.stripe_idempotency_window_seconds,
                )
                service.process_pending_refunds(limit=limit)
        except Exception as exc:  # noqa: BLE001
            logger.warning(
                "Pending refunds cycle failed error=%s",
                f"{type(exc).__name__}: {exc}"[:300],
            )

    def close(self) -> None:
        self._publisher.close()

    def process_pending_events(self, limit: int = 50) -> dict[str, int]:
        self._process_pending_refunds(limit=limit)
        events_data: list[
            tuple[
                int,
                str,
                str,
                int,
                datetime.datetime,
                int,
                int | None,
                str | None,
                dict[str, Any],
            ]
        ] = []

        with self._session_factory() as session:
            repo = PaymentRepository(session)
            pending = repo.list_pending_outbox_events(limit=limit)
            for ev in pending:
                events_data.append(
                    (
                        ev.id,
                        ev.event_id,
                        ev.event_type,
                        ev.event_version,
                        ev.occurred_at,
                        ev.order_id,
                        ev.payment_attempt_id,
                        ev.request_id,
                        dict(ev.payload),
                    )
                )

        stats = {"processed": len(events_data), "published": 0, "failed": 0}

        for (
            outbox_id,
            event_id,
            event_type,
            event_version,
            occurred_at,
            order_id,
            payment_attempt_id,
            ev_request_id,
            payload,
        ) in events_data:
            with request_id_context(ev_request_id):
                envelope = {
                    "event_id": event_id,
                    "event_type": event_type,
                    "event_version": event_version,
                    "occurred_at": occurred_at.isoformat(),
                    "producer": "payments",
                    "data": payload,
                }

                try:
                    self._publisher.publish_event(
                        routing_key=event_type,
                        envelope=envelope,
                    )
                except Exception as exc:  # noqa: BLE001
                    err_msg = f"{type(exc).__name__}: {exc}"[:1000]
                    logger.warning(
                        "Failed to publish payment outbox event event_id=%s event_type=%s order_id=%s payment_attempt_id=%s error=%s",
                        event_id,
                        event_type,
                        order_id,
                        payment_attempt_id,
                        err_msg,
                    )
                    with self._session_factory() as session:
                        repo = PaymentRepository(session)
                        event = repo.get_outbox_event_by_id_for_update(outbox_id)
                        if event and event.status == "pending":
                            event.retry_count += 1
                            event.last_error = err_msg
                            session.commit()
                    stats["failed"] += 1
                    record_worker_event("payments", "outbox", event_type, "failed")
                    continue

                now = datetime.datetime.now(datetime.UTC)
                with self._session_factory() as session:
                    repo = PaymentRepository(session)
                    event = repo.get_outbox_event_by_id_for_update(outbox_id)
                    if event and event.status == "pending":
                        event.status = "published"
                        event.published_at = now
                        event.processed_at = now
                        event.last_error = None
                        session.commit()
                logger.info(
                    "Published payment outbox event event_id=%s event_type=%s order_id=%s payment_attempt_id=%s",
                    event_id,
                    event_type,
                    order_id,
                    payment_attempt_id,
                )
                stats["published"] += 1
                record_worker_event("payments", "outbox", event_type, "success")

        return stats
