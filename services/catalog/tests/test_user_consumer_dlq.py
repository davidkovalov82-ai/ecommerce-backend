"""Интеграционный тест DLQ для Catalog через RabbitMQ policy (без потери существующей очереди)."""

from __future__ import annotations

import datetime
import json
import os
import urllib.parse
import uuid
from typing import Any

import httpx
import pika
import pytest

from app.models import SellerInboxEvent, SellerStatus
from app.user_consumer import RabbitMQUserEventConsumer


def _rmq_env() -> tuple[str, int, int, str, str]:
    host = os.environ.get("RABBITMQ_HOST", "127.0.0.1")
    port = int(os.environ.get("RABBITMQ_PORT", "5672"))
    mgmt_port = int(os.environ.get("RABBITMQ_MANAGEMENT_PORT", "15672"))
    user = os.environ.get("RABBITMQ_USER", "guest")
    password = os.environ.get("RABBITMQ_PASSWORD", "guest")
    return host, port, mgmt_port, user, password


def test_catalog_dlx_policy_preserves_existing_queue_and_dead_letters_bad_event(
    session_factory: Any,
) -> None:
    host, port, mgmt_port, user, password = _rmq_env()
    suffix = uuid.uuid4().hex[:8]
    exchange = f"users.events.test.{suffix}"
    queue = f"catalog.user_events.test.{suffix}"
    dlx = f"catalog.dlx.test.{suffix}"
    dlq = f"catalog.user_events.dlq.test.{suffix}"
    dlq_rk = f"catalog.user_events.dead.{suffix}"
    policy_name = f"catalog-user-events-dlx-test-{suffix}"

    creds = pika.PlainCredentials(user, password)
    conn = pika.BlockingConnection(
        pika.ConnectionParameters(host=host, port=port, credentials=creds)
    )
    try:
        ch = conn.channel()
        # 1. Имитируем существующую durable-очередь БЕЗ аргументов x-dead-letter-*
        ch.exchange_declare(exchange=exchange, exchange_type="topic", durable=True)
        ch.queue_declare(queue=queue, durable=True)
        ch.queue_bind(queue=queue, exchange=exchange, routing_key="user.*")

        valid_event_id = f"evt-valid-{suffix}"
        seller_id = 777001
        valid_body = json.dumps(
            {
                "event_id": valid_event_id,
                "event_type": "user.blocked",
                "user_id": seller_id,
                "status": "blocked",
                "occurred_at": datetime.datetime.now(datetime.UTC).isoformat(),
            }
        ).encode("utf-8")
        bad_body = json.dumps(
            {
                "event_id": f"evt-bad-{suffix}",
                "event_type": "user.unblocked",
                "user_id": seller_id,
                "status": "active",
            }
        ).encode("utf-8")

        ch.basic_publish(exchange=exchange, routing_key="user.blocked", body=valid_body)
        ch.basic_publish(exchange=exchange, routing_key="user.unblocked", body=bad_body)

        # 2. Запускаем consumer: policy подключает DLQ без PRECONDITION_FAILED и без потери сообщений
        consumer = RabbitMQUserEventConsumer(
            session_factory=session_factory,
            host=host,
            port=port,
            user=user,
            password=password,
            exchange=exchange,
            events_queue=queue,
            management_port=mgmt_port,
            dlx_exchange=dlx,
            dlq_queue=dlq,
            dlq_routing_key=dlq_rk,
            dlx_policy_name=policy_name,
            apply_dlx_policy=True,
        )
        processed = consumer.consume_available(max_messages=10)
        assert processed == 2

        with session_factory() as session:
            inbox = session.get(SellerInboxEvent, valid_event_id)
            status = session.get(SellerStatus, seller_id)
            assert inbox is not None
            assert status is not None and status.status == "blocked"

        # 3. Плохое сообщение оказалось в DLQ
        method, _props, dlq_body = ch.basic_get(queue=dlq, auto_ack=True)
        assert method is not None, "Expected invalid event to be routed to catalog DLQ"
        assert json.loads(dlq_body.decode("utf-8"))["event_id"] == f"evt-bad-{suffix}"
    except pika.exceptions.AMQPConnectionError:
        pytest.fail("RabbitMQ is not reachable for test_catalog_dlx_policy")
    finally:
        with conn.channel() as cleanup_ch:
            cleanup_ch.queue_delete(queue=queue)
            cleanup_ch.queue_delete(queue=dlq)
            cleanup_ch.exchange_delete(exchange=exchange)
            cleanup_ch.exchange_delete(exchange=dlx)
        conn.close()
        enc_vhost = urllib.parse.quote("/", safe="")
        httpx.delete(
            f"http://{host}:{mgmt_port}/api/policies/{enc_vhost}/{policy_name}",
            auth=(user, password),
            timeout=5.0,
        )
