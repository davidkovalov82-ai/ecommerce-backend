"""Процесор за публикуване на чакащи outbox събития към RabbitMQ (Transactional Outbox)."""

import datetime
import logging
import re
from collections.abc import Callable
from typing import Any

from sqlalchemy.orm import Session

from app.config import get_outbox_settings
from app.logging_config import request_id_context
from app.metrics import record_worker_event
from app.modules.cart.client import CartClient
from app.modules.cart.dependencies import resolve_cart_client
from app.modules.catalog.client import CatalogClient
from app.modules.catalog.dependencies import resolve_catalog_client
from app.modules.orders.payments_client import HttpPaymentsClient, PaymentsClient
from app.modules.orders.publisher import EventPublisher, RabbitMQEventPublisher
from app.modules.orders.repository import OrderRepository

logger = logging.getLogger(__name__)

_EMAIL_PATTERN = re.compile(r"[^\s@]+@[^\s@]+\.[^\s@]+")


def _sanitize_error_message(exc: Exception, payload: dict[str, Any]) -> str:
    """Премахва клиентски контакти (имейл/телефон) от текста на грешката преди запис или лог."""
    message = f"{type(exc).__name__}: {exc}"
    for key in ("customer_email", "customer_phone"):
        val = payload.get(key)
        if isinstance(val, str) and val.strip():
            message = message.replace(val.strip(), "[REDACTED]")
    message = _EMAIL_PATTERN.sub("[REDACTED_EMAIL]", message)
    return message[:1000]


class OutboxProcessor:
    """Чете чакащите outbox събития и ги публикува в RabbitMQ без DB заключване по време на I/O.

    Отбелязва събитието като 'published' едва след потвърждение от брокера и проверен маршрут.
    При грешка оставя записа в 'pending' със същия стабилен event_id за повторен опит.
    """

    def __init__(
        self,
        session_factory: Callable[[], Session],
        publisher: EventPublisher | None = None,
        cart_client: CartClient | None = None,
        catalog_client: CatalogClient | None = None,
        payments_client: PaymentsClient | None = None,
    ) -> None:
        self._session_factory = session_factory
        self._publisher = publisher or RabbitMQEventPublisher()
        self._cart_client = cart_client or resolve_cart_client()
        self._catalog_client = catalog_client or resolve_catalog_client()
        self._payments_client = payments_client

    def _resolve_payments_client(self) -> PaymentsClient:
        if self._payments_client is not None:
            return self._payments_client
        from app.main import app
        from app.modules.orders.dependencies import get_payments_client

        override = app.dependency_overrides.get(get_payments_client)
        if override is not None:
            return override()
        cfg = get_outbox_settings()
        return HttpPaymentsClient(
            base_url=cfg.payments_base_url,
            internal_token=cfg.payments_internal_auth_token or "",
            timeout_seconds=cfg.payments_timeout_seconds,
        )

    def close(self) -> None:
        """Затваря връзката на издателя при спиране на процеса."""
        self._publisher.close()

    def process_pending_events(self, limit: int = 50) -> dict[str, int]:
        """Публикува чакащите събития в RabbitMQ и обновява статуса в отделна кратка транзакция.

        Връща статистика: {"processed": int, "published": int, "failed": int}
        """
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
            repo = OrderRepository(session)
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
                        ev.shipment_id,
                        ev.request_id,
                        dict(ev.payload),
                    )
                )

        stats = {
            "processed": len(events_data),
            "published": 0,
            "failed": 0,
        }

        for (
            outbox_id,
            event_id,
            event_type,
            event_version,
            occurred_at,
            order_id,
            shipment_id,
            ev_request_id,
            payload,
        ) in events_data:
            with request_id_context(ev_request_id):
                ok = self._process_single_event(
                    outbox_id=outbox_id,
                    event_id=event_id,
                    event_type=event_type,
                    event_version=event_version,
                    occurred_at=occurred_at,
                    order_id=order_id,
                    shipment_id=shipment_id,
                    payload=payload,
                )
                if ok:
                    stats["published"] += 1
                    record_worker_event("orders", "outbox", event_type, "success")
                else:
                    stats["failed"] += 1
                    record_worker_event("orders", "outbox", event_type, "failed")

        return stats

    def _process_single_event(
        self,
        *,
        outbox_id: int,
        event_id: str,
        event_type: str,
        event_version: int,
        occurred_at: datetime.datetime,
        order_id: int,
        shipment_id: int | None,
        payload: dict[str, Any],
    ) -> bool:
        if event_type == "order.cart_clear":
            try:
                if self._cart_client:
                    self._cart_client.clear_purchased(
                        user_id=payload["user_id"],
                        items=payload.get("items"),
                        order_id=payload.get("order_id"),
                    )
            except Exception as exc:  # noqa: BLE001
                safe_error = _sanitize_error_message(exc, payload)
                logger.warning(
                    "Failed to clear cart for outbox event event_id=%s order_id=%s error=%s",
                    event_id,
                    order_id,
                    safe_error,
                )
                with self._session_factory() as session:
                    repo = OrderRepository(session)
                    event = repo.get_outbox_event_by_id_for_update(outbox_id)
                    if event and event.status == "pending":
                        event.retry_count += 1
                        event.last_error = safe_error
                        session.commit()
                return False

            now = datetime.datetime.now(datetime.UTC)
            with self._session_factory() as session:
                repo = OrderRepository(session)
                event = repo.get_outbox_event_by_id_for_update(outbox_id)
                if event and event.status == "pending":
                    event.status = "published"
                    event.published_at = now
                    event.processed_at = now
                    event.last_error = None
                    session.commit()
            logger.info(
                "Cleared cart for outbox event event_id=%s order_id=%s",
                event_id,
                order_id,
            )
            return True

        if event_type == "order.stock_release":
            try:
                if self._catalog_client:
                    self._catalog_client.release_stock(
                        order_id=payload["order_id"],
                    )
            except Exception as exc:  # noqa: BLE001
                safe_error = _sanitize_error_message(exc, payload)
                logger.warning(
                    "Failed to release stock for outbox event event_id=%s order_id=%s error=%s",
                    event_id,
                    order_id,
                    safe_error,
                )
                with self._session_factory() as session:
                    repo = OrderRepository(session)
                    event = repo.get_outbox_event_by_id_for_update(outbox_id)
                    if event and event.status == "pending":
                        event.retry_count += 1
                        event.last_error = safe_error
                        session.commit()
                return False

            now = datetime.datetime.now(datetime.UTC)
            with self._session_factory() as session:
                repo = OrderRepository(session)
                event = repo.get_outbox_event_by_id_for_update(outbox_id)
                if event and event.status == "pending":
                    event.status = "published"
                    event.published_at = now
                    event.processed_at = now
                    event.last_error = None
                    session.commit()
            logger.info(
                "Released stock for outbox event event_id=%s order_id=%s",
                event_id,
                order_id,
            )
            return True

        if event_type == "order.refund_requested":
            try:
                payments_client = self._resolve_payments_client()
                payments_client.request_refund(
                    order_id=int(payload["order_id"]),
                    amount_minor=int(payload["amount_minor"]),
                    currency=str(payload["currency"]),
                    idempotency_key=payload.get("idempotency_key"),
                )
            except Exception as exc:  # noqa: BLE001
                safe_error = _sanitize_error_message(exc, payload)
                logger.warning(
                    "Failed to request refund for outbox event event_id=%s order_id=%s error=%s",
                    event_id,
                    order_id,
                    safe_error,
                )
                with self._session_factory() as session:
                    repo = OrderRepository(session)
                    event = repo.get_outbox_event_by_id_for_update(outbox_id)
                    if event and event.status == "pending":
                        event.retry_count += 1
                        event.last_error = safe_error
                        session.commit()
                return False

            now = datetime.datetime.now(datetime.UTC)
            with self._session_factory() as session:
                repo = OrderRepository(session)
                event = repo.get_outbox_event_by_id_for_update(outbox_id)
                if event and event.status == "pending":
                    event.status = "published"
                    event.published_at = now
                    event.processed_at = now
                    event.last_error = None
                    session.commit()
            logger.info(
                "Requested refund for outbox event event_id=%s order_id=%s",
                event_id,
                order_id,
            )
            return True

        envelope = {
            "event_id": event_id,
            "event_type": event_type,
            "event_version": event_version,
            "occurred_at": occurred_at.isoformat(),
            "producer": "orders",
            "data": payload,
        }

        try:
            self._publisher.publish_event(
                routing_key=event_type,
                envelope=envelope,
            )
        except Exception as exc:  # noqa: BLE001
            safe_error = _sanitize_error_message(exc, payload)
            logger.warning(
                "Failed to publish outbox event event_id=%s event_type=%s order_id=%s shipment_id=%s error=%s",
                event_id,
                event_type,
                order_id,
                shipment_id,
                safe_error,
            )
            with self._session_factory() as session:
                repo = OrderRepository(session)
                event = repo.get_outbox_event_by_id_for_update(outbox_id)
                if event and event.status == "pending":
                    event.retry_count += 1
                    event.last_error = safe_error
                    session.commit()
            return False

        now = datetime.datetime.now(datetime.UTC)
        with self._session_factory() as session:
            repo = OrderRepository(session)
            event = repo.get_outbox_event_by_id_for_update(outbox_id)
            if event and event.status == "pending":
                event.status = "published"
                event.published_at = now
                event.processed_at = now
                event.last_error = None
                session.commit()
        logger.info(
            "Published outbox event event_id=%s event_type=%s order_id=%s shipment_id=%s",
            event_id,
            event_type,
            order_id,
            shipment_id,
        )
        return True
