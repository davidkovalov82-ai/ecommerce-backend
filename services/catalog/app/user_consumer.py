"""RabbitMQ consumer в Catalog за входящи събития за статус на потребители от Users."""

import contextlib
import datetime
import json
import logging
import re
import threading
import time
import urllib.parse
from collections.abc import Callable
from typing import Any

import httpx
import pika
import pika.exceptions
import psycopg
from sqlalchemy.exc import (
    DataError,
    DisconnectionError,
    InterfaceError,
    OperationalError,
)
from sqlalchemy.exc import (
    TimeoutError as SQLAlchemyTimeoutError,
)
from sqlalchemy.orm import Session

from app.config import get_worker_settings
from app.logging_config import extract_request_id_from_headers, request_id_context
from app.metrics import record_worker_cycle, record_worker_event
from app.repository import SellerStatusRepository

logger = logging.getLogger(__name__)

_KNOWN_USER_EVENT_TYPES = frozenset(
    {"user.blocked", "user.unblocked", "user.closed", "user.status_changed"}
)


def _safe_user_event_type(raw_event_type: object) -> str:
    if isinstance(raw_event_type, str) and raw_event_type in _KNOWN_USER_EVENT_TYPES:
        return raw_event_type
    return "other"


_TRANSIENT_DB_ERRORS = (
    OperationalError,
    InterfaceError,
    DisconnectionError,
    SQLAlchemyTimeoutError,
    psycopg.OperationalError,
    psycopg.InterfaceError,
    OSError,
    TimeoutError,
)


class RabbitMQUserEventConsumer:
    """Консумира user.* събития от RabbitMQ и обновява видимостта на продавачите в Catalog."""

    def __init__(
        self,
        session_factory: Callable[[], Session],
        *,
        host: str | None = None,
        port: int | None = None,
        user: str | None = None,
        password: str | None = None,
        vhost: str | None = None,
        exchange: str | None = None,
        events_queue: str | None = None,
        management_port: int | None = None,
        dlx_exchange: str | None = None,
        dlq_queue: str | None = None,
        dlq_routing_key: str | None = None,
        dlx_policy_name: str | None = None,
        apply_dlx_policy: bool = True,
        prefetch_count: int | None = None,
        retry_delay: float = 1.0,
        heartbeat_path: str | None = None,
    ) -> None:
        settings = get_worker_settings()
        self._session_factory = session_factory
        self.retry_delay = retry_delay
        self.heartbeat_path = heartbeat_path
        self.host = host or settings.rabbitmq_host
        self.port = port or settings.rabbitmq_port
        self.user = user or settings.rabbitmq_user
        self.password = password or settings.rabbitmq_password
        self.vhost = vhost or settings.rabbitmq_vhost
        self.exchange = exchange or settings.rabbitmq_users_exchange
        self.events_queue = events_queue or settings.rabbitmq_users_queue
        self.management_port = (
            management_port
            if management_port is not None
            else settings.rabbitmq_management_port
        )
        self.dlx_exchange = dlx_exchange or settings.rabbitmq_dlx_exchange
        self.dlq_queue = dlq_queue or settings.rabbitmq_dlq_queue
        self.dlq_routing_key = dlq_routing_key or settings.rabbitmq_dlq_routing_key
        self.dlx_policy_name = dlx_policy_name or settings.rabbitmq_dlx_policy_name
        self.apply_dlx_policy = apply_dlx_policy
        self.prefetch_count = (
            prefetch_count
            if prefetch_count is not None
            else settings.rabbitmq_prefetch_count
        )

    def _build_connection_parameters(self) -> pika.ConnectionParameters:
        credentials = pika.PlainCredentials(self.user, self.password)
        return pika.ConnectionParameters(
            host=self.host,
            port=self.port,
            virtual_host=self.vhost,
            credentials=credentials,
            heartbeat=30,
            blocked_connection_timeout=5.0,
            socket_timeout=5.0,
            connection_attempts=1,
        )

    def _ensure_dlx_policy(self) -> None:
        """Назначает DLX/DLQ через RabbitMQ policy без пересоздания существующей очереди."""
        encoded_vhost = urllib.parse.quote(self.vhost, safe="")
        encoded_policy = urllib.parse.quote(self.dlx_policy_name, safe="")
        url = f"http://{self.host}:{self.management_port}/api/policies/{encoded_vhost}/{encoded_policy}"
        body = {
            "pattern": f"^{re.escape(self.events_queue)}$",
            "definition": {
                "dead-letter-exchange": self.dlx_exchange,
                "dead-letter-routing-key": self.dlq_routing_key,
            },
            "apply-to": "queues",
            "priority": 1,
        }
        response = httpx.put(
            url,
            auth=(self.user, self.password),
            json=body,
            timeout=5.0,
        )
        if response.status_code not in (200, 201, 204):
            raise RuntimeError(
                f"Failed to apply RabbitMQ DLX policy {self.dlx_policy_name}: "
                f"HTTP {response.status_code}"
            )

    def ensure_topology(self, channel: Any) -> None:
        """Декларира топология (users.events -> catalog.user_events + catalog.dlx/DLQ через policy)."""
        channel.exchange_declare(
            exchange=self.exchange,
            exchange_type="topic",
            durable=True,
        )
        channel.exchange_declare(
            exchange=self.dlx_exchange,
            exchange_type="direct",
            durable=True,
        )
        channel.queue_declare(queue=self.dlq_queue, durable=True)
        channel.queue_bind(
            queue=self.dlq_queue,
            exchange=self.dlx_exchange,
            routing_key=self.dlq_routing_key,
        )
        # Намеренно без arguments (x-dead-letter-*), чтобы не ломать существующую durable-очередь;
        # маршрутизация в DLQ подключается через RabbitMQ policy.
        channel.queue_declare(
            queue=self.events_queue,
            durable=True,
        )
        channel.queue_bind(
            queue=self.events_queue,
            exchange=self.exchange,
            routing_key="user.*",
        )
        if self.apply_dlx_policy:
            self._ensure_dlx_policy()

    def _touch_heartbeat(self) -> None:
        if self.heartbeat_path:
            from app.heartbeat import write_heartbeat

            write_heartbeat(self.heartbeat_path)

    def _handle_message(
        self, channel: Any, method: Any, properties: Any, body: bytes
    ) -> bool:
        """Обработва събитие за потребител идемпотентно и защитено от стари събития."""
        incoming_request_id = extract_request_id_from_headers(
            getattr(properties, "headers", None)
        )
        with request_id_context(incoming_request_id):
            return self._handle_message_with_context(channel, method, body)

    def _handle_message_with_context(
        self, channel: Any, method: Any, body: bytes
    ) -> bool:
        try:
            payload = json.loads(body.decode("utf-8"))
        except (json.JSONDecodeError, UnicodeDecodeError) as exc:
            logger.warning("Unparseable user event body: %s; dead-lettering", exc)
            channel.basic_nack(delivery_tag=method.delivery_tag, requeue=False)
            record_worker_event("catalog", "user-consumer", "invalid", "dlq")
            return True

        if not isinstance(payload, dict):
            logger.warning(
                "User event payload is not a JSON object: %s; dropping", payload
            )
            channel.basic_nack(delivery_tag=method.delivery_tag, requeue=False)
            record_worker_event("catalog", "user-consumer", "invalid", "dlq")
            return True

        event_id = payload.get("event_id")
        event_type = payload.get("event_type", "user.status_changed")
        safe_event_type = _safe_user_event_type(event_type)
        user_id = payload.get("user_id")
        status = payload.get("status")
        occurred_at_raw = payload.get("occurred_at")

        if not event_id or not isinstance(event_id, str):
            logger.warning(
                "Missing or invalid event_id in payload: %s; dropping", payload
            )
            channel.basic_nack(delivery_tag=method.delivery_tag, requeue=False)
            record_worker_event("catalog", "user-consumer", "invalid", "dlq")
            return True

        try:
            seller_id = int(user_id)  # type: ignore[arg-type]
            if seller_id <= 0:
                raise ValueError("user_id must be positive")
        except (TypeError, ValueError) as exc:
            logger.warning(
                "Invalid user_id in user event: %s (%s); dropping", user_id, exc
            )
            channel.basic_nack(delivery_tag=method.delivery_tag, requeue=False)
            record_worker_event("catalog", "user-consumer", "invalid", "dlq")
            return True

        if (
            not status
            or not isinstance(status, str)
            or status not in ("active", "blocked", "closed")
        ):
            logger.warning("Invalid status in user event: %s; dropping", status)
            channel.basic_nack(delivery_tag=method.delivery_tag, requeue=False)
            record_worker_event("catalog", "user-consumer", "invalid", "dlq")
            return True

        if not occurred_at_raw:
            logger.warning(
                "Missing occurred_at in user event payload: %s; dead-lettering", payload
            )
            channel.basic_nack(delivery_tag=method.delivery_tag, requeue=False)
            record_worker_event("catalog", "user-consumer", "invalid", "dlq")
            return True

        try:
            event_time = datetime.datetime.fromisoformat(str(occurred_at_raw))
            if event_time.tzinfo is None:
                event_time = event_time.replace(tzinfo=datetime.UTC)
        except (ValueError, TypeError) as exc:
            logger.warning(
                "Invalid occurred_at in user event: %s (%s); dead-lettering",
                occurred_at_raw,
                exc,
            )
            channel.basic_nack(delivery_tag=method.delivery_tag, requeue=False)
            record_worker_event("catalog", "user-consumer", "invalid", "dlq")
            return True

        try:
            with self._session_factory() as session:
                repo = SellerStatusRepository(session)
                # 1. Атомарна дедупликация чрез опит за запис в inbox
                is_new = repo.record_inbox_event_idempotent(
                    event_id=str(event_id),
                    seller_id=seller_id,
                    event_type=str(event_type),
                    status=str(status),
                )
                if not is_new:
                    logger.info(
                        "User event %s already processed; acknowledging redelivery",
                        event_id,
                    )
                    session.commit()
                    channel.basic_ack(delivery_tag=method.delivery_tag)
                    record_worker_event(
                        "catalog", "user-consumer", safe_event_type, "duplicate"
                    )
                    return True

                # 2. Обновяване на статус със защита от по-стари събития
                repo.upsert_status(
                    seller_id=seller_id,
                    status=str(status),
                    updated_at=event_time,
                )
                session.commit()

            channel.basic_ack(delivery_tag=method.delivery_tag)
            record_worker_event("catalog", "user-consumer", safe_event_type, "success")
            return True
        except DataError as exc:
            logger.warning(
                "Dead-lettering user event DataError event_id=%s seller_id=%s error=%s",
                event_id,
                seller_id,
                exc,
            )
            channel.basic_nack(delivery_tag=method.delivery_tag, requeue=False)
            record_worker_event("catalog", "user-consumer", safe_event_type, "dlq")
            return True
        except _TRANSIENT_DB_ERRORS as exc:
            logger.warning(
                "Temporary DB failure processing user event %s: %s; requeuing with delay",
                event_id,
                exc,
            )
            if self.retry_delay > 0:
                time.sleep(self.retry_delay)
            channel.basic_nack(delivery_tag=method.delivery_tag, requeue=True)
            record_worker_event("catalog", "user-consumer", safe_event_type, "requeued")
            return False
        except Exception as exc:  # noqa: BLE001
            logger.error(
                "Unexpected non-retryable error processing user event %s: %s; dropping",
                event_id,
                exc,
            )
            channel.basic_nack(delivery_tag=method.delivery_tag, requeue=False)
            record_worker_event("catalog", "user-consumer", safe_event_type, "dlq")
            return True

    def consume_available(self, max_messages: int = 100) -> int:
        """Извлича наличните събития еднократно (за тестове)."""
        connection: pika.BlockingConnection | None = None
        channel: Any = None
        processed = 0

        try:
            connection = pika.BlockingConnection(self._build_connection_parameters())
            channel = connection.channel()
            self.ensure_topology(channel)

            for _ in range(max_messages):
                method, properties, body = channel.basic_get(
                    queue=self.events_queue, auto_ack=False
                )
                if method is None:
                    break
                self._handle_message(channel, method, properties, body)
                processed += 1
        finally:
            if channel is not None:
                with contextlib.suppress(Exception):
                    if channel.is_open:
                        channel.close()
            if connection is not None:
                with contextlib.suppress(Exception):
                    if connection.is_open:
                        connection.close()

        return processed

    def run(
        self,
        stop_event: threading.Event | None = None,
        *,
        reconnect_delay_seconds: float = 1.0,
    ) -> None:
        """Постоянен цикъл за консумация на събития с автоматично повторно свързване."""
        while stop_event is None or not stop_event.is_set():
            connection: pika.BlockingConnection | None = None
            channel: Any = None
            try:
                connection = pika.BlockingConnection(
                    self._build_connection_parameters()
                )
                channel = connection.channel()
                self.ensure_topology(channel)
                channel.basic_qos(prefetch_count=self.prefetch_count)
                logger.info(
                    "Connected to RabbitMQ queue=%s exchange=%s",
                    self.events_queue,
                    self.exchange,
                )
                self._touch_heartbeat()
                record_worker_cycle("catalog", "user-consumer", success=True)

                for method, properties, body in channel.consume(
                    queue=self.events_queue,
                    auto_ack=False,
                    inactivity_timeout=0.5,
                ):
                    if stop_event is not None and stop_event.is_set():
                        break
                    if method is None:
                        self._touch_heartbeat()
                        record_worker_cycle("catalog", "user-consumer", success=True)
                        continue
                    if self._handle_message(channel, method, properties, body):
                        self._touch_heartbeat()
                        record_worker_cycle("catalog", "user-consumer", success=True)
                    else:
                        record_worker_cycle("catalog", "user-consumer", success=False)
            except (
                pika.exceptions.AMQPConnectionError,
                pika.exceptions.AMQPChannelError,
                httpx.HTTPError,
                OSError,
                TimeoutError,
                RuntimeError,
            ) as exc:
                record_worker_cycle("catalog", "user-consumer", success=False)
                logger.warning(
                    "RabbitMQ connection lost (%s); reconnecting in %.1fs...",
                    exc,
                    reconnect_delay_seconds,
                )
                if stop_event is not None:
                    stop_event.wait(timeout=reconnect_delay_seconds)
            finally:
                if channel is not None:
                    with contextlib.suppress(Exception):
                        if channel.is_open:
                            channel.close()
                if connection is not None:
                    with contextlib.suppress(Exception):
                        if connection.is_open:
                            connection.close()
