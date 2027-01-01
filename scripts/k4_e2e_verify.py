"""Изолирана E2E проверка на К4 върху реални PostgreSQL, RabbitMQ и Mailpit контейнери."""

from __future__ import annotations

import base64
import datetime
import hashlib
import hmac
import json
import os
import socketserver
import ssl
import subprocess
import sys
import tempfile
import threading
import time
import uuid
from collections.abc import Callable
from pathlib import Path
from typing import Any, Self

import httpx
import pika
import psycopg
from prometheus_client.parser import text_string_to_metric_families
from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker

# Задаваме E2E настройки преди импорт на app модулите от services/notifications
ROOT_DIR = Path(__file__).resolve().parent.parent
NOTIFICATIONS_DIR = ROOT_DIR / "services" / "notifications"
if str(NOTIFICATIONS_DIR) not in sys.path:
    sys.path.insert(0, str(NOTIFICATIONS_DIR))

os.environ["DB_HOST"] = "127.0.0.1"
os.environ["DB_PORT"] = "55432"
os.environ["DB_USER"] = "notifications_app"
os.environ["DB_PASSWORD"] = "notifications_app"
os.environ["DB_NAME"] = "notifications"
os.environ["RABBITMQ_HOST"] = "127.0.0.1"
os.environ["RABBITMQ_PORT"] = "55672"
os.environ["RABBITMQ_USER"] = "guest"
os.environ["RABBITMQ_PASSWORD"] = "guest"

from app.email_sender import EmailDeliveryError, EmailSender
from app.models import InboxEvent, NotificationDelivery
from app.worker import DeliveryWorker
from e2e_common import (
    DEFAULT_SHIPPING_ADDRESS as DEFAULT_ADDRESS,
)
from e2e_common import (
    GATEWAY_URL as COMMERCE_API_URL,
)
from e2e_common import (
    MAILPIT_API_URL,
    NOTIFICATIONS_DSN,
    PAYMENTS_API_URL,
    PAYMENTS_DSN,
    SMS_MOCK_URL,
    STRIPE_WEBHOOK_SECRET,
)
from e2e_common import (
    ORDERS_DSN as COMMERCE_DSN,
)
from e2e_common import (
    compose_cmd as _compose_cmd,
)
from e2e_common import (
    register_and_login as _register_and_login,
)
from e2e_common import (
    wait_until as _wait_until,
)

COMPOSE_PROJECT = os.environ.get("COMPOSE_PROJECT_NAME", "commerce-k4-e2e")
NOTIFICATIONS_SQLALCHEMY_URL = "postgresql+psycopg://notifications_app:notifications_app@127.0.0.1:55432/notifications"


def wait_until[T](
    description: str,
    predicate: Callable[[], T | None],
    *,
    timeout_seconds: float = 35.0,
    poll_interval: float = 0.25,
) -> T:
    return _wait_until(
        description,
        predicate,
        timeout_seconds=timeout_seconds,
        poll_interval=poll_interval,
    )


def compose_cmd(*args: str) -> None:
    _compose_cmd(COMPOSE_PROJECT, *args)


def register_and_login(
    email: str, password: str = "VeryStrongPassword123!"
) -> tuple[int, str]:
    return _register_and_login(
        email, password, gateway_url=COMMERCE_API_URL, timeout=5.0
    )


def create_product(token: str, *, title: str, price_minor: int, stock: int = 10) -> int:
    resp = httpx.post(
        f"{COMMERCE_API_URL}/products",
        headers={"Authorization": f"Bearer {token}"},
        json={
            "title": title,
            "price_minor": price_minor,
            "currency": "EUR",
            "stock": stock,
            "active": True,
        },
        timeout=5.0,
    )
    assert resp.status_code == 201, f"Create product failed: {resp.text}"
    return int(resp.json()["id"])


def add_to_cart(token: str, product_id: int, quantity: int) -> None:
    resp = httpx.put(
        f"{COMMERCE_API_URL}/cart/items/{product_id}",
        headers={"Authorization": f"Bearer {token}"},
        json={"quantity": quantity},
        timeout=5.0,
    )
    assert resp.status_code == 200, f"Add to cart failed: {resp.text}"


def create_order_and_pay_via_stripe_webhook(
    token: str,
    *,
    phone: str = "+359888100200",
) -> tuple[int, int]:
    """Създава поръчка през API и я потвърждава единствено през Stripe webhook пътя."""
    address = {**DEFAULT_ADDRESS, "phone": phone}
    order_resp = httpx.post(
        f"{COMMERCE_API_URL}/orders",
        headers={
            "Authorization": f"Bearer {token}",
            "Idempotency-Key": str(uuid.uuid4()),
        },
        json={"shipping_address": address},
        timeout=5.0,
    )
    assert order_resp.status_code == 201, f"Order create failed: {order_resp.text}"
    order_data = order_resp.json()
    order_id = int(order_data["id"])
    total_minor = int(order_data["total_minor"])

    # Създаваме реална Checkout Session чрез Commerce -> Payments -> Mock Stripe
    co_resp = httpx.post(
        f"{COMMERCE_API_URL}/orders/{order_id}/checkout-session",
        headers={"Authorization": f"Bearer {token}"},
        timeout=5.0,
    )
    assert co_resp.status_code == 200, f"Checkout session failed: {co_resp.text}"
    stripe_session_id = co_resp.json()["session_id"]

    webhook_event = {
        "id": f"evt_e2e_{uuid.uuid4().hex[:16]}",
        "type": "checkout.session.completed",
        "livemode": False,
        "data": {
            "object": {
                "id": stripe_session_id,
                "livemode": False,
                "payment_status": "paid",
                "amount_total": total_minor,
                "currency": "eur",
                "client_reference_id": str(order_id),
                "metadata": {
                    "order_id": str(order_id),
                    "attempt_key": f"order_{order_id}_attempt_1",
                },
            }
        },
    }
    payload_bytes = json.dumps(webhook_event).encode("utf-8")
    ts = int(time.time())
    signed = f"{ts}.".encode() + payload_bytes
    sig = hmac.new(
        STRIPE_WEBHOOK_SECRET.encode("utf-8"),
        signed,
        hashlib.sha256,
    ).hexdigest()

    wh_resp = httpx.post(
        f"{PAYMENTS_API_URL}/webhooks/stripe",
        content=payload_bytes,
        headers={"Stripe-Signature": f"t={ts},v1={sig}"},
        timeout=5.0,
    )
    assert wh_resp.status_code == 200, f"Webhook failed: {wh_resp.text}"
    assert wh_resp.json()["status"] == "success"

    def _order_is_paid() -> bool | None:
        check_order = httpx.get(
            f"{COMMERCE_API_URL}/orders/{order_id}",
            headers={"Authorization": f"Bearer {token}"},
            timeout=5.0,
        )
        assert check_order.status_code == 200
        return True if check_order.json()["status"] == "paid" else None

    wait_until(
        f"Order {order_id} status became paid via Payments->RabbitMQ", _order_is_paid
    )
    return order_id, total_minor


def get_mailpit_messages(
    recipient_email: str,
    subject_contains: str | None = None,
) -> list[dict[str, Any]]:
    resp = httpx.get(f"{MAILPIT_API_URL}/api/v1/messages", timeout=3.0)
    resp.raise_for_status()
    messages = resp.json().get("messages", [])
    matched = [
        m
        for m in messages
        if any(to.get("Address") == recipient_email for to in m.get("To", []))
    ]
    if subject_contains is not None:
        matched = [m for m in matched if subject_contains in m.get("Subject", "")]
    return matched


def get_mailpit_detail(msg_id: str) -> dict[str, Any]:
    resp = httpx.get(f"{MAILPIT_API_URL}/api/v1/message/{msg_id}", timeout=3.0)
    resp.raise_for_status()
    return resp.json()


def get_sms_sent_for_phone(phone: str) -> list[dict[str, Any]]:
    resp = httpx.get(f"{SMS_MOCK_URL}/_sent", timeout=3.0)
    resp.raise_for_status()
    return [m for m in resp.json().get("messages", []) if m.get("to") == phone]


def get_outbox_rows(
    order_id: int, event_type: str | None = None
) -> list[dict[str, Any]]:
    with psycopg.connect(COMMERCE_DSN) as conn, conn.cursor() as cur:
        if event_type:
            cur.execute(
                """
                SELECT id, event_id, event_type, status, retry_count, last_error, shipment_id
                FROM order_outbox_events
                WHERE order_id = %s AND event_type = %s
                ORDER BY id ASC
                """,
                (order_id, event_type),
            )
        else:
            cur.execute(
                """
                SELECT id, event_id, event_type, status, retry_count, last_error, shipment_id
                FROM order_outbox_events
                WHERE order_id = %s
                ORDER BY id ASC
                """,
                (order_id,),
            )
        cols = [d.name for d in cur.description]
        return [dict(zip(cols, row, strict=True)) for row in cur.fetchall()]


def get_rabbitmq_queue_count(queue_name: str) -> int:
    params = pika.ConnectionParameters(
        host="127.0.0.1",
        port=55672,
        credentials=pika.PlainCredentials("guest", "guest"),
        connection_attempts=1,
        socket_timeout=3.0,
    )
    conn = pika.BlockingConnection(params)
    try:
        ch = conn.channel()
        res = ch.queue_declare(queue=queue_name, passive=True)
        return int(res.method.message_count)
    finally:
        conn.close()


def _assert_db_access_denied(dsn: str) -> None:
    """Проверява изричен PostgreSQL отказ в достъпа (42501 / permission denied), не срив на мрежата."""
    try:
        with psycopg.connect(dsn, connect_timeout=3):
            raise AssertionError(
                f"Expected permission denied for {dsn}, connection succeeded!"
            )
    except psycopg.OperationalError as exc:
        msg = str(exc).lower()
        sqlstate = getattr(exc, "sqlstate", None)
        assert sqlstate == "42501" or "permission denied for database" in msg, (
            f"Expected PostgreSQL permission denied (42501), got connection error: {exc!r}"
        )


def verify_db_isolation() -> None:
    print(
        "-> [Isolation] Checking non-superuser roles commerce_app and notifications_app cannot read each other's DB..."
    )
    with psycopg.connect(COMMERCE_DSN, connect_timeout=3) as conn, conn.cursor() as cur:
        cur.execute("SELECT rolsuper FROM pg_roles WHERE rolname = current_user")
        assert cur.fetchone()[0] is False
        cur.execute("SELECT COUNT(*) FROM order_outbox_events")
        assert cur.fetchone() is not None

    with (
        psycopg.connect(NOTIFICATIONS_DSN, connect_timeout=3) as conn,
        conn.cursor() as cur,
    ):
        cur.execute("SELECT rolsuper FROM pg_roles WHERE rolname = current_user")
        assert cur.fetchone()[0] is False
        cur.execute("SELECT COUNT(*) FROM inbox_events")
        assert cur.fetchone() is not None

    with psycopg.connect(PAYMENTS_DSN, connect_timeout=3) as conn, conn.cursor() as cur:
        cur.execute("SELECT rolsuper FROM pg_roles WHERE rolname = current_user")
        assert cur.fetchone()[0] is False
        cur.execute("SELECT COUNT(*) FROM payment_attempts")
        assert cur.fetchone() is not None

    _assert_db_access_denied(
        "postgresql://notifications_app:notifications_app@127.0.0.1:55432/commerce"
    )
    _assert_db_access_denied(
        "postgresql://commerce_app:commerce_app@127.0.0.1:55432/notifications"
    )
    _assert_db_access_denied(
        "postgresql://payments_app:payments_app@127.0.0.1:55432/commerce"
    )
    _assert_db_access_denied(
        "postgresql://commerce_app:commerce_app@127.0.0.1:55432/payments"
    )
    try:
        _assert_db_access_denied(
            "postgresql://notifications_app:notifications_app@127.0.0.1:59999/commerce"
        )
        raise AssertionError("Closed port should not pass access-denied check")
    except AssertionError:
        pass


def verify_scenario_1(seller_token: str) -> None:
    print(
        "-> [Scenario 1] Notifications stopped -> payment succeeds -> starts -> email & SMS delivered once"
    )
    compose_cmd("stop", "notifications")

    email = f"s1_{uuid.uuid4().hex[:8]}@example.com"
    phone = f"+359881{uuid.uuid4().int % 1000000:06d}"
    _, buyer_token = register_and_login(email)
    pid = create_product(seller_token, title="E2E Item S1", price_minor=3500)
    add_to_cart(buyer_token, pid, 1)

    order_id, _ = create_order_and_pay_via_stripe_webhook(buyer_token, phone=phone)

    # Commerce публикува в RabbitMQ докато Notifications е спрян
    wait_until(
        "Scenario 1 outbox event published",
        lambda: (
            (rows := get_outbox_rows(order_id, event_type="order.paid"))
            and rows[0]["status"] == "published"
            and rows[0]
        ),
    )
    assert len(get_mailpit_messages(email, subject_contains="платена")) == 0
    assert len(get_sms_sent_for_phone(phone)) == 0

    # Пускаме Notifications без второ плащане или webhook
    compose_cmd("start", "notifications")

    msgs = wait_until(
        "Scenario 1 Mailpit email delivered",
        lambda: (
            m
            if len(m := get_mailpit_messages(email, subject_contains="платена")) == 1
            else None
        ),
    )
    detail = get_mailpit_detail(msgs[0]["ID"])
    assert f"#{order_id}" in detail["Subject"]
    assert "35.00" in detail["Text"]
    wait_until(
        "Scenario 1 order.created email delivered",
        lambda: (
            m
            if len(m := get_mailpit_messages(email, subject_contains="създадена")) == 1
            else None
        ),
    )

    sms_list = wait_until(
        "Scenario 1 SMS delivered",
        lambda: s if len(s := get_sms_sent_for_phone(phone)) == 1 else None,
    )
    assert f"#{order_id}" in sms_list[0]["body"]


def verify_scenario_2(seller_token: str) -> None:
    print(
        "-> [Scenario 2] RabbitMQ stopped -> order becomes paid, stays in Outbox -> recovers -> notification arrives"
    )
    email = f"s2_{uuid.uuid4().hex[:8]}@example.com"
    phone = f"+359882{uuid.uuid4().int % 1000000:06d}"
    _, buyer_token = register_and_login(email)
    pid = create_product(seller_token, title="E2E Item S2", price_minor=4200)
    add_to_cart(buyer_token, pid, 1)

    # Спираме orders-outbox, за да заплатим поръчката и да спрем RabbitMQ преди публикуване
    compose_cmd("stop", "orders-outbox")
    outbox_cid = _compose_cmd(
        COMPOSE_PROJECT,
        "ps",
        "-a",
        "-q",
        "orders-outbox",
        capture_output=True,
    ).stdout.strip()
    assert outbox_cid, "orders-outbox container not found"
    try:
        order_id, _ = create_order_and_pay_via_stripe_webhook(buyer_token, phone=phone)
        compose_cmd("stop", "rabbitmq")
    finally:
        # Стартираме само контейнера без depends_on, за да остане RabbitMQ спрян
        subprocess.run(["docker", "start", outbox_cid], check=True)

    # Изчакваме outbox daemon-ът да направи поне 1 неуспешен опит при спрян брокер
    row_pending = wait_until(
        "Scenario 2 outbox retry_count >= 1 while RabbitMQ down",
        lambda: (
            r[0]
            if (r := get_outbox_rows(order_id, event_type="order.paid"))
            and r[0]["status"] == "pending"
            and r[0]["retry_count"] >= 1
            else None
        ),
    )
    stable_event_id = row_pending["event_id"]
    assert len(get_mailpit_messages(email, subject_contains="платена")) == 0

    # Възстановяваме RabbitMQ
    compose_cmd("start", "rabbitmq")
    wait_until(
        "Scenario 2 RabbitMQ healthy and outbox published with same event_id",
        lambda: (
            r[0]
            if (r := get_outbox_rows(order_id, event_type="order.paid"))
            and r[0]["status"] == "published"
            and r[0]["event_id"] == stable_event_id
            else None
        ),
    )

    wait_until(
        "Scenario 2 Mailpit email delivered after broker recovery",
        lambda: (
            m
            if len(m := get_mailpit_messages(email, subject_contains="платена")) == 1
            else None
        ),
    )
    wait_until(
        "Scenario 2 SMS delivered after broker recovery",
        lambda: s if len(s := get_sms_sent_for_phone(phone)) == 1 else None,
    )


def verify_scenario_3(seller_token: str) -> None:
    print(
        "-> [Scenario 3] Notifications commits DB then drops connection BEFORE ack -> real RabbitMQ redelivers -> 1 task per channel"
    )
    # Спираме контейнера notifications, за да изпълним реален consumer с прекъсване на TCP преди ack
    compose_cmd("stop", "notifications")
    try:
        # Уверяваме се, че опашката е празна преди сценария
        wait_until(
            "notifications.events queue empty before Scenario 3",
            lambda: (
                True if get_rabbitmq_queue_count("notifications.events") == 0 else None
            ),
        )

        email = f"s3_{uuid.uuid4().hex[:8]}@example.com"
        phone = f"+359883{uuid.uuid4().int % 1000000:06d}"
        _, buyer_token = register_and_login(email)
        pid = create_product(seller_token, title="E2E Item S3", price_minor=1900)
        add_to_cart(buyer_token, pid, 1)

        order_id, _ = create_order_and_pay_via_stripe_webhook(buyer_token, phone=phone)

        row = wait_until(
            "Scenario 3 outbox published to RabbitMQ",
            lambda: (
                r[0]
                if (r := get_outbox_rows(order_id, event_type="order.paid"))
                and r[0]["status"] == "published"
                else None
            ),
        )
        target_event_id = row["event_id"]

        wait_until(
            "Scenario 3 message sitting in real RabbitMQ queue",
            lambda: (
                True if get_rabbitmq_queue_count("notifications.events") >= 1 else None
            ),
        )

        # Стартираме реален consumer в отделен процес, който прекратява процеса/връзката (os._exit)
        # веднага след DB commit и ПРЕДИ RabbitMQ basic_ack
        crash_script = """
import os
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from app.consumer import RabbitMQEventConsumer
from app.models import InboxEvent, NotificationDelivery

target_event_id = os.environ["TARGET_EVENT_ID"]
db_url = os.environ["NOTIFICATIONS_SQLALCHEMY_URL"]
engine = create_engine(db_url, pool_pre_ping=True)
sf = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)

def drop_before_ack(ev, _ch, _method):
    if ev.event_id == target_event_id:
        with sf() as s:
            assert s.get(InboxEvent, target_event_id) is not None
            deliveries = s.query(NotificationDelivery).filter(NotificationDelivery.event_id == target_event_id).count()
            assert deliveries == 2
        os._exit(137)

consumer = RabbitMQEventConsumer(
    session_factory=sf,
    host="127.0.0.1",
    port=55672,
    before_ack_hook=drop_before_ack,
)
consumer.consume_available(max_messages=10, idle_timeout_seconds=1.0)
"""
        env = dict(os.environ)
        env["TARGET_EVENT_ID"] = target_event_id
        env["NOTIFICATIONS_SQLALCHEMY_URL"] = NOTIFICATIONS_SQLALCHEMY_URL
        proc = subprocess.run(
            [sys.executable, "-c", crash_script],
            cwd=NOTIFICATIONS_DIR,
            env=env,
            check=False,
        )
        assert proc.returncode == 137, (
            f"Expected crash return code 137 before ack, got {proc.returncode}"
        )

        # Потвърждаваме, че истинският RabbitMQ е върнал непотвърденото съобщение обратно в опашката
        wait_until(
            "Scenario 3 unacked message requeued by real RabbitMQ",
            lambda: (
                True if get_rabbitmq_queue_count("notifications.events") >= 1 else None
            ),
        )
    finally:
        compose_cmd("start", "notifications")

    # След рестарта notifications приема redelivery от RabbitMQ и доставя точно веднъж
    wait_until(
        "Scenario 3 Mailpit email delivered once",
        lambda: (
            m
            if len(m := get_mailpit_messages(email, subject_contains="платена")) == 1
            else None
        ),
    )
    wait_until(
        "Scenario 3 SMS delivered once",
        lambda: s if len(s := get_sms_sent_for_phone(phone)) == 1 else None,
    )

    engine = create_engine(NOTIFICATIONS_SQLALCHEMY_URL, pool_pre_ping=True)
    notif_sf = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)
    try:

        def _both_sent() -> list[NotificationDelivery] | None:
            with notif_sf() as s:
                rows = (
                    s.execute(
                        select(NotificationDelivery)
                        .where(NotificationDelivery.event_id == target_event_id)
                        .order_by(NotificationDelivery.channel)
                    )
                    .scalars()
                    .all()
                )
                if len(rows) == 2 and all(d.status == "sent" for d in rows):
                    return rows
                return None

        deliveries = wait_until("Scenario 3 exactly 2 sent delivery rows", _both_sent)
        assert [d.channel for d in deliveries] == ["email", "sms"]
        assert len(get_mailpit_messages(email, subject_contains="платена")) == 1
        assert len(get_sms_sent_for_phone(phone)) == 1
    finally:
        engine.dispose()


def verify_scenario_4(seller_token: str) -> None:
    print(
        "-> [Scenario 4] SMTP down -> SMS succeeds independently -> SMTP recovers -> only email retries"
    )
    compose_cmd("stop", "mailpit")

    email = f"s4_{uuid.uuid4().hex[:8]}@example.com"
    phone = f"+359884{uuid.uuid4().int % 1000000:06d}"
    _, buyer_token = register_and_login(email)
    pid = create_product(seller_token, title="E2E Item S4", price_minor=5100)
    add_to_cart(buyer_token, pid, 1)

    order_id, _ = create_order_and_pay_via_stripe_webhook(buyer_token, phone=phone)
    row = wait_until(
        "Scenario 4 outbox published",
        lambda: (
            r[0]
            if (r := get_outbox_rows(order_id, event_type="order.paid"))
            and r[0]["status"] == "published"
            else None
        ),
    )
    event_id = row["event_id"]

    engine = create_engine(NOTIFICATIONS_SQLALCHEMY_URL, pool_pre_ping=True)
    notif_sf = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)
    try:

        def _sms_done_email_pending() -> bool:
            with notif_sf() as s:
                rows = {
                    d.channel: d
                    for d in s.execute(
                        select(NotificationDelivery).where(
                            NotificationDelivery.event_id == event_id
                        )
                    )
                    .scalars()
                    .all()
                }
                return (
                    "sms" in rows
                    and "email" in rows
                    and rows["sms"].status == "sent"
                    and rows["sms"].attempt_count == 1
                    and rows["email"].status == "pending"
                    and rows["email"].attempt_count >= 1
                    and bool(rows["email"].last_error)
                )

        wait_until(
            "Scenario 4 SMS sent independently while email fails SMTP",
            _sms_done_email_pending,
        )
        assert len(get_sms_sent_for_phone(phone)) == 1

        # Възстановяваме SMTP (Mailpit)
        compose_cmd("start", "mailpit")

        def _email_recovered_sms_not_repeated() -> bool:
            with notif_sf() as s:
                rows = {
                    d.channel: d
                    for d in s.execute(
                        select(NotificationDelivery).where(
                            NotificationDelivery.event_id == event_id
                        )
                    )
                    .scalars()
                    .all()
                }
                return (
                    rows["email"].status == "sent"
                    and rows["sms"].status == "sent"
                    and rows["sms"].attempt_count == 1
                )

        wait_until(
            "Scenario 4 email retried and delivered after SMTP recovery",
            _email_recovered_sms_not_repeated,
        )
        wait_until(
            "Scenario 4 Mailpit received email",
            lambda: (
                m
                if len(m := get_mailpit_messages(email, subject_contains="платена"))
                == 1
                else None
            ),
        )
        # Потвърждаваме, че SMS mock е получил точно 1 SMS за цялото време
        assert len(get_sms_sent_for_phone(phone)) == 1
    finally:
        engine.dispose()


def verify_scenario_5() -> None:
    print(
        "-> [Scenario 5] Two sellers ship two shipments -> two separate events & two emails with isolated items"
    )
    _, anna_token = register_and_login(f"anna_{uuid.uuid4().hex[:6]}@example.com")
    _, boris_token = register_and_login(f"boris_{uuid.uuid4().hex[:6]}@example.com")
    buyer_email = f"s5_clara_{uuid.uuid4().hex[:8]}@example.com"
    buyer_phone = f"+359885{uuid.uuid4().int % 1000000:06d}"
    _, buyer_token = register_and_login(buyer_email)

    p_headphones = create_product(anna_token, title="Слушалки Sony", price_minor=5000)
    p_cable = create_product(anna_token, title="USB-C кабел", price_minor=1500)
    p_book = create_product(boris_token, title="Книга Python", price_minor=2000)

    add_to_cart(buyer_token, p_headphones, 1)
    add_to_cart(buyer_token, p_cable, 2)
    add_to_cart(buyer_token, p_book, 1)

    order_id, _ = create_order_and_pay_via_stripe_webhook(
        buyer_token, phone=buyer_phone
    )

    # Изчакваме първото писмо (за плащането)
    wait_until(
        "Scenario 5 order.paid email delivered",
        lambda: (
            m
            if len(m := get_mailpit_messages(buyer_email, subject_contains="платена"))
            == 1
            else None
        ),
    )

    # Намираме пратките на Анна и Борис през API
    anna_shipments = httpx.get(
        f"{COMMERCE_API_URL}/seller/shipments",
        headers={"Authorization": f"Bearer {anna_token}"},
        timeout=5.0,
    ).json()["items"]
    boris_shipments = httpx.get(
        f"{COMMERCE_API_URL}/seller/shipments",
        headers={"Authorization": f"Bearer {boris_token}"},
        timeout=5.0,
    ).json()["items"]

    anna_sh_id = next(s["id"] for s in anna_shipments if s["order_id"] == order_id)
    boris_sh_id = next(s["id"] for s in boris_shipments if s["order_id"] == order_id)

    ship1 = httpx.post(
        f"{COMMERCE_API_URL}/seller/shipments/{anna_sh_id}/ship",
        headers={"Authorization": f"Bearer {anna_token}"},
        timeout=5.0,
    )
    assert ship1.status_code == 200
    ship2 = httpx.post(
        f"{COMMERCE_API_URL}/seller/shipments/{boris_sh_id}/ship",
        headers={"Authorization": f"Bearer {boris_token}"},
        timeout=5.0,
    )
    assert ship2.status_code == 200

    # Очакваме общо 4 имейла: 1 order.created + 1 order.paid + 2 shipment.shipped (и само 3 SMS)
    all_msgs = wait_until(
        "Scenario 5 all 4 emails delivered (created + paid + 2 shipments)",
        lambda: m if len(m := get_mailpit_messages(buyer_email)) == 4 else None,
    )

    details = [get_mailpit_detail(m["ID"]) for m in all_msgs]
    created_email = next(
        d for d in details if f"#{order_id} е създадена" in d["Subject"]
    )
    assert "100.00 EUR" in created_email["Text"]
    paid_email = next(
        d for d in details if f"платена поръчка #{order_id}" in d["Subject"]
    )
    assert "100.00 EUR" in paid_email["Text"]
    ship_anna = next(d for d in details if f"пратка #{anna_sh_id} " in d["Subject"])
    ship_boris = next(d for d in details if f"пратка #{boris_sh_id} " in d["Subject"])

    assert "Слушалки Sony" in ship_anna["Text"]
    assert "USB-C кабел" in ship_anna["Text"]
    assert "Книга Python" not in ship_anna["Text"]

    assert "Книга Python" in ship_boris["Text"]
    assert "Слушалки Sony" not in ship_boris["Text"]
    assert "USB-C кабел" not in ship_boris["Text"]

    wait_until(
        "Scenario 5 3 SMS delivered (paid + 2 shipments)",
        lambda: s if len(s := get_sms_sent_for_phone(buyer_phone)) == 3 else None,
    )

    outbox_rows = [
        r
        for r in get_outbox_rows(order_id)
        if r["event_type"] in ("order.paid", "shipment.shipped")
    ]
    assert len(outbox_rows) == 3
    assert len({r["event_id"] for r in outbox_rows}) == 3


def _get_service_container_state(service_name: str) -> dict[str, Any]:
    cid_res = _compose_cmd(
        COMPOSE_PROJECT,
        "ps",
        "-q",
        service_name,
        capture_output=True,
    )
    cid = cid_res.stdout.strip()
    assert cid, f"Container id not found for {service_name}"
    insp_res = subprocess.run(
        ["docker", "inspect", cid],
        cwd=ROOT_DIR,
        capture_output=True,
        text=True,
        check=True,
    )
    info = json.loads(insp_res.stdout)[0]
    return {
        "id": info["Id"],
        "pid": int(info["State"]["Pid"]),
        "restart_count": int(info.get("RestartCount", 0)),
    }


def _peek_dlq_payloads(queue_name: str = "notifications.events.dlq") -> list[str]:
    resp = httpx.post(
        f"http://127.0.0.1:55673/api/queues/%2F/{queue_name}/get",
        auth=("guest", "guest"),
        json={"count": 50, "ackmode": "ack_requeue_true", "encoding": "auto"},
        timeout=3.0,
    )
    resp.raise_for_status()
    return [str(item.get("payload", "")) for item in resp.json()]


def verify_dlq_and_legacy_no_phone() -> None:
    print(
        "-> [Bonus] Unknown event_version / 5000-digit int -> DLQ, same consumer processes next valid message without leaks"
    )
    consumer_state_before = _get_service_container_state("notifications")
    params = pika.ConnectionParameters(
        host="127.0.0.1",
        port=55672,
        credentials=pika.PlainCredentials("guest", "guest"),
        connection_attempts=1,
        socket_timeout=3.0,
    )
    conn = pika.BlockingConnection(params)
    legacy_event_id = str(uuid.uuid4())
    legacy_email = f"legacy_nophone_{uuid.uuid4().hex[:8]}@example.com"
    marker_contact = "e2e-poison-marker@example.com"
    marker_5k = "e2e-5k-marker@example.com"
    huge_digits = "9" * 5000
    try:
        ch = conn.channel()
        ch.confirm_delivery()

        # Проверка за липсващ маршрут: mandatory=True + confirm_delivery -> UnroutableError
        try:
            ch.basic_publish(
                exchange="commerce.events",
                routing_key="order.unroutable_test",
                body=b"{}",
                properties=pika.BasicProperties(delivery_mode=2),
                mandatory=True,
            )
            raise AssertionError("Expected UnroutableError for unbound routing key")
        except pika.exceptions.UnroutableError:
            pass

        bad_version_msg = json.dumps(
            {
                "event_id": str(uuid.uuid4()),
                "event_type": "order.paid",
                "event_version": 99,
                "occurred_at": datetime.datetime.now(datetime.UTC).isoformat(),
                "producer": "commerce",
                "data": {
                    "order_id": 999,
                    "customer_email": "bad@example.com",
                    "total_minor": 100,
                    "currency": "EUR",
                },
            }
        ).encode("utf-8")
        ch.basic_publish(
            exchange="commerce.events",
            routing_key="order.paid",
            body=bad_version_msg,
            properties=pika.BasicProperties(
                delivery_mode=2, content_type="application/json"
            ),
            mandatory=True,
        )

        # order_id = 2**63 (над PostgreSQL BIGINT) -> DLQ
        bigint_overflow_msg = json.dumps(
            {
                "event_id": str(uuid.uuid4()),
                "event_type": "order.paid",
                "event_version": 1,
                "occurred_at": datetime.datetime.now(datetime.UTC).isoformat(),
                "producer": "commerce",
                "data": {
                    "order_id": 2**63,
                    "customer_email": "bad@example.com",
                    "total_minor": 100,
                    "currency": "EUR",
                },
            }
        ).encode("utf-8")
        ch.basic_publish(
            exchange="commerce.events",
            routing_key="order.paid",
            body=bigint_overflow_msg,
            properties=pika.BasicProperties(
                delivery_mode=2, content_type="application/json"
            ),
            mandatory=True,
        )

        # Обект с тестова контактна метка вместо event_version -> DLQ и без теч в логовете
        poison_obj_msg = json.dumps(
            {
                "event_id": f"raw-{marker_contact}",
                "event_type": f"raw-type-{marker_contact}",
                "event_version": {"contact": marker_contact},
                "data": {"order_id": 1},
            }
        ).encode("utf-8")
        ch.basic_publish(
            exchange="commerce.events",
            routing_key="order.paid",
            body=poison_obj_msg,
            properties=pika.BasicProperties(
                delivery_mode=2, content_type="application/json"
            ),
            mandatory=True,
        )

        # Недоверен JSON с 5000-цифрено число (ValueError в json.loads) -> DLQ без краш на consumer
        poison_5k_msg = (
            '{"event_id": "raw-5k-'
            + marker_5k
            + '", "event_type": "raw-5k-type-'
            + marker_5k
            + '", "event_version": 1, '
            '"occurred_at": "'
            + datetime.datetime.now(datetime.UTC).isoformat()
            + '", "producer": "commerce", "data": {"order_id": '
            + huge_digits
            + ', "customer_email": "'
            + marker_5k
            + '", "total_minor": 100, "currency": "EUR"}}'
        ).encode("utf-8")
        ch.basic_publish(
            exchange="commerce.events",
            routing_key="order.paid",
            body=poison_5k_msg,
            properties=pika.BasicProperties(
                delivery_mode=2, content_type="application/json"
            ),
            mandatory=True,
        )

        # Старо събитие без полето customer_phone веднага след лошите -> същият consumer го обработва
        legacy_msg = json.dumps(
            {
                "event_id": legacy_event_id,
                "event_type": "order.paid",
                "event_version": 1,
                "occurred_at": datetime.datetime.now(datetime.UTC).isoformat(),
                "producer": "commerce",
                "data": {
                    "order_id": 999001,
                    "customer_email": legacy_email,
                    "total_minor": 2500,
                    "currency": "EUR",
                },
            }
        ).encode("utf-8")
        ch.basic_publish(
            exchange="commerce.events",
            routing_key="order.paid",
            body=legacy_msg,
            properties=pika.BasicProperties(
                delivery_mode=2, content_type="application/json"
            ),
            mandatory=True,
        )
    finally:
        conn.close()

    wait_until(
        "Invalid / 5000-digit / overflow / unknown-version events dead-lettered into notifications.events.dlq",
        lambda: (
            True if get_rabbitmq_queue_count("notifications.events.dlq") >= 4 else None
        ),
    )
    dlq_payloads = _peek_dlq_payloads()
    assert any(marker_5k in body and ("9" * 100) in body for body in dlq_payloads), (
        "Expected 5000-digit poison payload in notifications.events.dlq"
    )
    assert any(marker_contact in body for body in dlq_payloads), (
        "Expected poison object payload in notifications.events.dlq"
    )
    logs_res = _compose_cmd(
        COMPOSE_PROJECT,
        "logs",
        "--no-color",
        "notifications",
        capture_output=True,
    )
    assert marker_contact not in logs_res.stdout
    assert marker_5k not in logs_res.stdout
    assert "raw-" not in logs_res.stdout
    assert "9" * 64 not in logs_res.stdout
    wait_until(
        "Legacy event email delivered",
        lambda: m if len(m := get_mailpit_messages(legacy_email)) == 1 else None,
    )
    consumer_state_after = _get_service_container_state("notifications")
    assert consumer_state_after["id"] == consumer_state_before["id"]
    assert consumer_state_after["pid"] == consumer_state_before["pid"]
    assert (
        consumer_state_after["restart_count"]
        == consumer_state_before["restart_count"]
        == 0
    )

    engine = create_engine(NOTIFICATIONS_SQLALCHEMY_URL, pool_pre_ping=True)
    notif_sf = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)
    try:

        def _legacy_statuses() -> dict[str, NotificationDelivery] | None:
            with notif_sf() as s:
                rows = {
                    d.channel: d
                    for d in s.execute(
                        select(NotificationDelivery).where(
                            NotificationDelivery.event_id == legacy_event_id
                        )
                    )
                    .scalars()
                    .all()
                }
                if (
                    "email" in rows
                    and "sms" in rows
                    and rows["email"].status == "sent"
                    and rows["sms"].status == "skipped"
                ):
                    return rows
                return None

        rows = wait_until(
            "Legacy event email sent & sms skipped with reason", _legacy_statuses
        )
        assert rows["sms"].last_error == "missing_customer_phone"
    finally:
        engine.dispose()


def _generate_e2e_smtp_cert(cert_dir: Path) -> tuple[Path, Path]:
    cert_path = cert_dir / "smtp.crt"
    key_path = cert_dir / "smtp.key"
    cfg_path = cert_dir / "openssl.cnf"
    cfg_path.write_text(
        "[req]\n"
        "distinguished_name = dn\n"
        "x509_extensions = v3_ext\n"
        "prompt = no\n"
        "[dn]\n"
        "CN = 127.0.0.1\n"
        "[v3_ext]\n"
        "basicConstraints = CA:TRUE\n"
        "subjectAltName = IP:127.0.0.1,DNS:localhost\n",
        encoding="utf-8",
    )
    subprocess.run(
        [
            "openssl",
            "req",
            "-x509",
            "-newkey",
            "rsa:2048",
            "-nodes",
            "-keyout",
            str(key_path),
            "-out",
            str(cert_path),
            "-days",
            "2",
            "-config",
            str(cfg_path),
        ],
        check=True,
        capture_output=True,
    )
    return cert_path, key_path


class _LocalSmtpServer:
    def __init__(
        self,
        *,
        cert_path: Path,
        key_path: Path,
        implicit_tls: bool,
        username: str,
        password: str,
        rcpt_code_sequence: list[int] | None = None,
    ) -> None:
        self.implicit_tls = implicit_tls
        self.username = username
        self.password = password
        self.rcpt_codes = list(rcpt_code_sequence or [])
        self.received_messages: list[str] = []
        self._lock = threading.Lock()
        self.ssl_ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        self.ssl_ctx.load_cert_chain(certfile=str(cert_path), keyfile=str(key_path))

        outer = self

        class _Handler(socketserver.StreamRequestHandler):
            def handle(self) -> None:
                sock = self.connection
                rfile = self.rfile
                wfile = self.wfile

                def _send(line: str) -> None:
                    wfile.write((line + "\r\n").encode("utf-8"))
                    wfile.flush()

                _send("220 localhost ESMTP ready")
                authenticated = False
                in_tls = outer.implicit_tls
                while True:
                    raw = rfile.readline()
                    if not raw:
                        break
                    cmd_line = raw.decode("utf-8", errors="replace").strip()
                    upper = cmd_line.upper()
                    if upper.startswith(("EHLO", "HELO")):
                        _send("250-localhost")
                        if not outer.implicit_tls and not in_tls:
                            _send("250-STARTTLS")
                        _send("250 AUTH PLAIN")
                    elif upper == "STARTTLS" and not outer.implicit_tls:
                        _send("220 Ready to start TLS")
                        sock = outer.ssl_ctx.wrap_socket(sock, server_side=True)
                        rfile = sock.makefile("rb")
                        wfile = sock.makefile("wb")
                        in_tls = True
                    elif upper.startswith("AUTH PLAIN"):
                        parts = cmd_line.split(" ", 2)
                        if len(parts) < 3:
                            _send("334 ")
                            token_b64 = rfile.readline().decode("utf-8").strip()
                        else:
                            token_b64 = parts[2].strip()
                        try:
                            decoded = base64.b64decode(token_b64).decode("utf-8")
                            _authz, user, pwd = decoded.split("\x00")
                        except Exception:  # noqa: BLE001
                            user, pwd = "", ""
                        if user == outer.username and pwd == outer.password:
                            authenticated = True
                            _send("235 2.7.0 Authentication successful")
                        else:
                            _send("535 5.7.8 Authentication credentials invalid")
                    elif upper.startswith("MAIL FROM:"):
                        if not authenticated:
                            _send("530 5.7.0 Authentication required")
                        else:
                            _send("250 2.1.0 OK")
                    elif upper.startswith("RCPT TO:"):
                        with outer._lock:
                            code = outer.rcpt_codes.pop(0) if outer.rcpt_codes else 250
                        if code == 250:
                            _send("250 2.1.5 OK")
                        else:
                            _send(f"{code} simulated recipient failure")
                    elif upper == "DATA":
                        _send("354 End data with <CR><LF>.<CR><LF>")
                        chunks: list[str] = []
                        while True:
                            data_line = rfile.readline().decode(
                                "utf-8", errors="replace"
                            )
                            if not data_line or data_line in (".\r\n", ".\n"):
                                break
                            chunks.append(data_line)
                        with outer._lock:
                            outer.received_messages.append("".join(chunks))
                        _send("250 2.0.0 Ok: queued")
                    elif upper == "QUIT":
                        _send("221 2.0.0 Bye")
                        break
                    else:
                        _send("500 Unknown command")

        class _Server(socketserver.ThreadingTCPServer):
            allow_reuse_address = True
            daemon_threads = True

        self._server = _Server(("127.0.0.1", 0), _Handler)
        if self.implicit_tls:
            self._server.socket = self.ssl_ctx.wrap_socket(
                self._server.socket, server_side=True
            )
        self.port = int(self._server.server_address[1])
        self._thread = threading.Thread(target=self._server.serve_forever, daemon=True)

    def __enter__(self) -> Self:
        self._thread.start()
        return self

    def __exit__(self, *_args: object) -> None:
        self._server.shutdown()
        self._server.server_close()


def _wait_delivery_status(
    notif_sf: sessionmaker[Any],
    *,
    order_id: int,
    channel: str,
    expected_status: str,
    event_type: str | None = None,
) -> NotificationDelivery:
    def _check() -> NotificationDelivery | None:
        with notif_sf() as s:
            stmt = (
                select(NotificationDelivery)
                .join(InboxEvent, NotificationDelivery.event_id == InboxEvent.event_id)
                .where(
                    InboxEvent.order_id == order_id,
                    NotificationDelivery.channel == channel,
                )
            )
            if event_type is not None:
                stmt = stmt.where(InboxEvent.event_type == event_type)
            row = s.execute(stmt).scalar_one_or_none()
            if row is not None and row.status == expected_status:
                return row
            return None

    return wait_until(
        f"Delivery order_id={order_id} channel={channel} -> {expected_status}",
        _check,
        timeout_seconds=35.0,
    )


def verify_stage5_smtp_tls_and_errors() -> None:
    print(
        "-> [Stage 5 SMTP] Verifying local TLS/STARTTLS, auth/cert errors, and 451 vs 550 retry policy..."
    )
    smtp_user = "e2e-mailer"
    smtp_secret = "super-smtp-secret-e2e-999"

    # Credentials without encryption must fail immediately
    try:
        EmailSender(
            host="127.0.0.1",
            port=51025,
            security="none",
            username=smtp_user,
            password=smtp_secret,
        )
        raise AssertionError("Expected ValueError for SMTP creds with security=none")
    except ValueError as exc:
        assert "forbidden when SMTP_SECURITY=none" in str(exc)

    with tempfile.TemporaryDirectory(prefix="stage5_smtp_e2e_") as tmp_dir:
        cert_path, key_path = _generate_e2e_smtp_cert(Path(tmp_dir))

        for security in ("tls", "starttls"):
            with _LocalSmtpServer(
                cert_path=cert_path,
                key_path=key_path,
                implicit_tls=(security == "tls"),
                username=smtp_user,
                password=smtp_secret,
            ) as srv:
                sender = EmailSender(
                    host="127.0.0.1",
                    port=srv.port,
                    from_email="noreply@example.com",
                    security=security,  # type: ignore[arg-type]
                    username=smtp_user,
                    password=smtp_secret,
                    ca_file=str(cert_path),
                    timeout=5.0,
                )
                sender.send_order_paid_email(
                    to_email=f"tls-{security}@example.com",
                    order_id=991001,
                    total_minor=1234,
                    currency="EUR",
                )
                assert len(srv.received_messages) == 1

                bad_auth_sender = EmailSender(
                    host="127.0.0.1",
                    port=srv.port,
                    from_email="noreply@example.com",
                    security=security,  # type: ignore[arg-type]
                    username=smtp_user,
                    password="wrong-smtp-password-e2e",
                    ca_file=str(cert_path),
                    timeout=5.0,
                )
                try:
                    bad_auth_sender.send_order_paid_email(
                        to_email="buyer@example.com",
                        order_id=991002,
                        total_minor=1234,
                        currency="EUR",
                    )
                    raise AssertionError("Expected auth_error for wrong SMTP password")
                except EmailDeliveryError as exc:
                    assert exc.retryable is False
                    assert exc.error_kind == "auth_error"
                    assert "wrong-smtp-password-e2e" not in str(exc)

                untrusted_sender = EmailSender(
                    host="127.0.0.1",
                    port=srv.port,
                    from_email="noreply@example.com",
                    security=security,  # type: ignore[arg-type]
                    username=smtp_user,
                    password=smtp_secret,
                    ca_file=None,
                    timeout=5.0,
                )
                try:
                    untrusted_sender.send_order_paid_email(
                        to_email="buyer@example.com",
                        order_id=991003,
                        total_minor=1234,
                        currency="EUR",
                    )
                    raise AssertionError("Expected tls_error for untrusted SMTP cert")
                except EmailDeliveryError as exc:
                    assert exc.retryable is False
                    assert exc.error_kind == "tls_error"

        # Pause container worker briefly so local DeliveryWorker exclusively processes our 451/550 rows
        engine = create_engine(NOTIFICATIONS_SQLALCHEMY_URL, pool_pre_ping=True)
        notif_sf = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)
        try:

            def _no_active_deliveries() -> bool | None:
                with notif_sf() as s:
                    row = s.execute(
                        select(NotificationDelivery.id).where(
                            NotificationDelivery.status.in_(("pending", "processing"))
                        )
                    ).first()
                    return True if row is None else None

            wait_until(
                "No pending/processing email deliveries before pausing notifications",
                _no_active_deliveries,
                timeout_seconds=15.0,
            )
            compose_cmd("stop", "notifications")
            try:
                now = datetime.datetime.now(datetime.UTC)
                temp_event_id = str(uuid.uuid4())
                perm_event_id = str(uuid.uuid4())

                # 451 (temporary) -> retried once -> 250 sent without duplicate
                with _LocalSmtpServer(
                    cert_path=cert_path,
                    key_path=key_path,
                    implicit_tls=False,
                    username=smtp_user,
                    password=smtp_secret,
                    rcpt_code_sequence=[451, 250],
                ) as srv_temp:
                    with notif_sf() as s:
                        s.add(
                            InboxEvent(
                                event_id=temp_event_id,
                                event_type="order.paid",
                                event_version=1,
                                order_id=992001,
                                payload={
                                    "order_id": 992001,
                                    "customer_email": "retry451@example.com",
                                    "total_minor": 1500,
                                    "currency": "EUR",
                                },
                                occurred_at=now,
                            )
                        )
                        s.add(
                            NotificationDelivery(
                                event_id=temp_event_id,
                                channel="email",
                                status="pending",
                                max_attempts=3,
                                next_retry_at=now,
                            )
                        )
                        s.commit()

                    worker_temp = DeliveryWorker(
                        notif_sf,
                        email_sender=EmailSender(
                            host="127.0.0.1",
                            port=srv_temp.port,
                            from_email="noreply@example.com",
                            security="starttls",
                            username=smtp_user,
                            password=smtp_secret,
                            ca_file=str(cert_path),
                            timeout=5.0,
                        ),
                        email_retry_delay_seconds=0,
                        delivery_lease_seconds=30,
                        provider_timeout_seconds=5.0,
                    )
                    stats_1 = worker_temp.process_once(limit=10)
                    assert stats_1["retried"] == 1 and stats_1["sent"] == 0, stats_1
                    stats_2 = worker_temp.process_once(limit=10)
                    assert stats_2["sent"] == 1, stats_2
                    assert len(srv_temp.received_messages) == 1
                    with notif_sf() as s:
                        row = s.execute(
                            select(NotificationDelivery).where(
                                NotificationDelivery.event_id == temp_event_id,
                                NotificationDelivery.channel == "email",
                            )
                        ).scalar_one()
                        assert row.status == "sent" and row.attempt_count == 2

                # 550 (permanent) -> failed on attempt 1, zero retries
                with _LocalSmtpServer(
                    cert_path=cert_path,
                    key_path=key_path,
                    implicit_tls=True,
                    username=smtp_user,
                    password=smtp_secret,
                    rcpt_code_sequence=[550, 250],
                ) as srv_perm:
                    with notif_sf() as s:
                        s.add(
                            InboxEvent(
                                event_id=perm_event_id,
                                event_type="order.paid",
                                event_version=1,
                                order_id=992002,
                                payload={
                                    "order_id": 992002,
                                    "customer_email": "perm550@example.com",
                                    "total_minor": 1500,
                                    "currency": "EUR",
                                },
                                occurred_at=now,
                            )
                        )
                        s.add(
                            NotificationDelivery(
                                event_id=perm_event_id,
                                channel="email",
                                status="pending",
                                max_attempts=5,
                                next_retry_at=now,
                            )
                        )
                        s.commit()

                    worker_perm = DeliveryWorker(
                        notif_sf,
                        email_sender=EmailSender(
                            host="127.0.0.1",
                            port=srv_perm.port,
                            from_email="noreply@example.com",
                            security="tls",
                            username=smtp_user,
                            password=smtp_secret,
                            ca_file=str(cert_path),
                            timeout=5.0,
                        ),
                        email_retry_delay_seconds=0,
                        delivery_lease_seconds=30,
                        provider_timeout_seconds=5.0,
                    )
                    stats_p = worker_perm.process_once(limit=10)
                    assert stats_p["failed"] == 1 and stats_p["retried"] == 0, stats_p
                    assert len(srv_perm.received_messages) == 0
                    with notif_sf() as s:
                        row = s.execute(
                            select(NotificationDelivery).where(
                                NotificationDelivery.event_id == perm_event_id,
                                NotificationDelivery.channel == "email",
                            )
                        ).scalar_one()
                        assert row.status == "failed" and row.attempt_count == 1
            finally:
                compose_cmd("start", "notifications")
                wait_until(
                    "notifications container restarted and running",
                    lambda: (
                        True
                        if _get_service_container_state("notifications").get("pid", 0)
                        > 0
                        else None
                    ),
                    timeout_seconds=20.0,
                )
        finally:
            engine.dispose()


def _scrape_notifications_metrics() -> dict[
    tuple[str, tuple[tuple[str, str], ...]], float
]:
    res = _compose_cmd(
        COMPOSE_PROJECT,
        "exec",
        "-T",
        "notifications",
        "python",
        "-c",
        (
            "import urllib.request; "
            "print(urllib.request.urlopen('http://127.0.0.1:9106/metrics', timeout=3).read().decode())"
        ),
        capture_output=True,
    )
    samples: dict[tuple[str, tuple[tuple[str, str], ...]], float] = {}
    for family in text_string_to_metric_families(res.stdout):
        for sample in family.samples:
            key = (sample.name, tuple(sorted(sample.labels.items())))
            samples[key] = float(sample.value)
    return samples


def verify_stage5_twilio_error_split_metrics_and_logs(seller_token: str) -> None:
    print(
        "-> [Stage 5 Twilio] Verifying 429 retry (no duplicate), 400/401 non-retry, metrics, and ERROR auth logs..."
    )
    engine = create_engine(NOTIFICATIONS_SQLALCHEMY_URL, pool_pre_ping=True)
    notif_sf = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)
    try:
        try:
            product_id = create_product(
                seller_token, title="Stage5 Twilio Item", price_minor=1900, stock=10
            )
            _, buyer_token = register_and_login(
                f"stage5_twilio_{uuid.uuid4().hex[:8]}@example.com"
            )

            # 1) 429 transient -> retries and delivers once without duplicate
            httpx.post(
                f"{SMS_MOCK_URL}/_control",
                json={"reset": True, "fail_once_status": 429, "error_code": 20429},
                timeout=3.0,
            ).raise_for_status()
            phone_429 = f"+359881{uuid.uuid4().int % 1000000:06d}"
            add_to_cart(buyer_token, product_id, 1)
            order_429, _ = create_order_and_pay_via_stripe_webhook(
                buyer_token, phone=phone_429
            )
            row_429 = _wait_delivery_status(
                notif_sf, order_id=order_429, channel="sms", expected_status="sent"
            )
            assert row_429.attempt_count >= 2, (
                f"Expected retry on 429, got attempt_count={row_429.attempt_count}"
            )
            sms_429 = get_sms_sent_for_phone(phone_429)
            assert len(sms_429) == 1, f"Expected 1 SMS after 429 retry, got {sms_429}"

            # 2) 400 invalid number -> permanent failure on attempt 1, email still sent
            httpx.post(
                f"{SMS_MOCK_URL}/_control",
                json={"reset": True, "status_code": 400, "error_code": 21211},
                timeout=3.0,
            ).raise_for_status()
            phone_400 = f"+359882{uuid.uuid4().int % 1000000:06d}"
            add_to_cart(buyer_token, product_id, 1)
            order_400, _ = create_order_and_pay_via_stripe_webhook(
                buyer_token, phone=phone_400
            )
            row_400 = _wait_delivery_status(
                notif_sf, order_id=order_400, channel="sms", expected_status="failed"
            )
            assert row_400.attempt_count == 1
            assert "twilio_http_400" in (row_400.last_error or "")
            _wait_delivery_status(
                notif_sf,
                order_id=order_400,
                channel="email",
                expected_status="sent",
                event_type="order.paid",
            )

            # 3) 401 auth error -> permanent failure on attempt 1, visible in metrics & ERROR logs
            httpx.post(
                f"{SMS_MOCK_URL}/_control",
                json={"reset": True, "status_code": 401, "error_code": 20003},
                timeout=3.0,
            ).raise_for_status()
            phone_401 = f"+359883{uuid.uuid4().int % 1000000:06d}"
            add_to_cart(buyer_token, product_id, 1)
            order_401, _ = create_order_and_pay_via_stripe_webhook(
                buyer_token, phone=phone_401
            )
            row_401 = _wait_delivery_status(
                notif_sf, order_id=order_401, channel="sms", expected_status="failed"
            )
            assert row_401.attempt_count == 1
            assert "twilio_http_401" in (row_401.last_error or "")
            _wait_delivery_status(
                notif_sf,
                order_id=order_401,
                channel="email",
                expected_status="sent",
                event_type="order.paid",
            )
        finally:
            httpx.post(
                f"{SMS_MOCK_URL}/_control", json={"reset": True}, timeout=3.0
            ).raise_for_status()

        metrics_map = _scrape_notifications_metrics()
        auth_err_val = metrics_map.get(
            (
                "notification_provider_auth_errors_total",
                (("channel", "sms"), ("provider", "twilio")),
            ),
            0.0,
        )
        perm_auth_val = metrics_map.get(
            (
                "notification_deliveries_failed_total",
                (("channel", "sms"), ("reason", "auth_error")),
            ),
            0.0,
        )
        perm_invalid_val = metrics_map.get(
            (
                "notification_deliveries_failed_total",
                (("channel", "sms"), ("reason", "invalid_recipient")),
            ),
            0.0,
        )
        assert auth_err_val >= 1.0, (
            f"Expected twilio auth error metric >= 1, got {auth_err_val}"
        )
        assert perm_auth_val >= 1.0, (
            f"Expected permanent auth_error metric >= 1, got {perm_auth_val}"
        )
        assert perm_invalid_val >= 1.0, (
            f"Expected permanent invalid_recipient metric >= 1, got {perm_invalid_val}"
        )

        logs_res = _compose_cmd(
            COMPOSE_PROJECT,
            "logs",
            "--no-color",
            "notifications",
            capture_output=True,
        )
        assert "Twilio authentication failed status=401" in logs_res.stdout
        assert "ERROR" in logs_res.stdout
        for forbidden_secret in (
            "sk_test_k5_e2e_mock_key_1234567890",
            "whsec_k4_e2e_secret_stripe_commerce_32_bytes_ok",
            "super-smtp-secret-e2e-999",
            "wrong-smtp-password-e2e",
        ):
            assert forbidden_secret not in logs_res.stdout
    finally:
        engine.dispose()


def verify_stage5_dlq_tool_notifications() -> None:
    print(
        "-> [Stage 5 DLQ Tool] Verifying read-only inspect masking and idempotent replay..."
    )
    tool_path = str(ROOT_DIR / "scripts" / "dlq_tool.py")

    # 1) Read-only inspect on real notifications.events.dlq keeps all poison messages in DLQ
    before_count = get_rabbitmq_queue_count("notifications.events.dlq")
    assert before_count >= 1
    inspect_main = subprocess.run(
        [
            sys.executable,
            tool_path,
            "--queue",
            "notifications",
            "--host",
            "127.0.0.1",
            "--port",
            "55672",
            "--limit",
            "10",
        ],
        capture_output=True,
        text=True,
        check=False,
    )
    assert inspect_main.returncode == 0, (
        f"dlq_tool inspect failed (rc={inspect_main.returncode}): "
        f"stdout={inspect_main.stdout!r} stderr={inspect_main.stderr!r}"
    )
    assert "remain in DLQ" in inspect_main.stdout
    assert get_rabbitmq_queue_count("notifications.events.dlq") == before_count

    # 2) Replay an already-ingested valid order.paid event via isolated temp DLQ -> zero duplicates
    with psycopg.connect(NOTIFICATIONS_DSN) as conn, conn.cursor() as cur:
        cur.execute(
            """
            SELECT event_id, event_type, event_version, occurred_at, payload
            FROM inbox_events
            WHERE event_type = 'order.paid'
              AND payload->>'customer_email' IS NOT NULL
              AND payload->>'customer_phone' IS NOT NULL
            ORDER BY received_at DESC
            LIMIT 1
            """
        )
        row = cur.fetchone()
    assert row is not None, "Expected at least one order.paid inbox event"
    event_id, event_type, event_version, occurred_at, payload = row
    if isinstance(payload, str):
        payload = json.loads(payload)
    raw_email = str(payload["customer_email"])
    raw_phone = str(payload["customer_phone"])

    emails_before = len(get_mailpit_messages(raw_email))
    sms_before = len(get_sms_sent_for_phone(raw_phone))

    temp_dlq = f"notifications.events.dlq.e2e_{uuid.uuid4().hex[:8]}"
    params = pika.ConnectionParameters(
        host="127.0.0.1",
        port=55672,
        credentials=pika.PlainCredentials("guest", "guest"),
        connection_attempts=1,
        socket_timeout=3.0,
    )
    conn = pika.BlockingConnection(params)
    try:
        ch = conn.channel()
        ch.queue_declare(queue=temp_dlq, durable=True)
        dup_body = json.dumps(
            {
                "event_id": event_id,
                "event_type": event_type,
                "event_version": event_version,
                "occurred_at": occurred_at.isoformat(),
                "producer": "commerce",
                "data": payload,
            }
        ).encode("utf-8")
        ch.basic_publish(
            exchange="",
            routing_key=temp_dlq,
            body=dup_body,
            properties=pika.BasicProperties(
                delivery_mode=2,
                content_type="application/json",
                message_id=event_id,
                type=event_type,
            ),
            mandatory=True,
        )
    finally:
        conn.close()

    try:
        inspect_dup = subprocess.run(
            [
                sys.executable,
                tool_path,
                "--queue",
                temp_dlq,
                "--host",
                "127.0.0.1",
                "--port",
                "55672",
                "--limit",
                "5",
            ],
            capture_output=True,
            text=True,
            check=False,
        )
        assert inspect_dup.returncode == 0, (
            f"dlq_tool inspect_dup failed (rc={inspect_dup.returncode}): "
            f"stdout={inspect_dup.stdout!r} stderr={inspect_dup.stderr!r}"
        )
        assert raw_email not in inspect_dup.stdout, "Email leaked in dlq_tool output!"
        assert raw_phone not in inspect_dup.stdout, "Phone leaked in dlq_tool output!"
        assert get_rabbitmq_queue_count(temp_dlq) == 1

        replay_res = subprocess.run(
            [
                sys.executable,
                tool_path,
                "--queue",
                temp_dlq,
                "--target-queue",
                "notifications.events",
                "--replay",
                "--limit",
                "1",
                "--host",
                "127.0.0.1",
                "--port",
                "55672",
            ],
            capture_output=True,
            text=True,
            check=False,
        )
        assert replay_res.returncode == 0, (
            f"dlq_tool replay failed (rc={replay_res.returncode}): "
            f"stdout={replay_res.stdout!r} stderr={replay_res.stderr!r}"
        )
        assert "replayed=1" in replay_res.stdout
        assert raw_email not in replay_res.stdout
        assert raw_phone not in replay_res.stdout
        assert get_rabbitmq_queue_count(temp_dlq) == 0

        wait_until(
            "notifications.events drained after idempotent replay",
            lambda: (
                True if get_rabbitmq_queue_count("notifications.events") == 0 else None
            ),
            timeout_seconds=15.0,
        )
        time.sleep(1.0)
        assert len(get_mailpit_messages(raw_email)) == emails_before
        assert len(get_sms_sent_for_phone(raw_phone)) == sms_before
    finally:
        conn = pika.BlockingConnection(params)
        try:
            conn.channel().queue_delete(queue=temp_dlq)
        finally:
            conn.close()


def main() -> None:
    wait_until(
        "Orders API ready",
        lambda: (
            True
            if httpx.get("http://127.0.0.1:58005/health", timeout=2.0).status_code
            == 200
            else None
        ),
    )
    wait_until(
        "Payments API ready",
        lambda: (
            True
            if httpx.get(f"{PAYMENTS_API_URL}/health", timeout=2.0).status_code == 200
            else None
        ),
    )
    wait_until(
        "Mailpit ready",
        lambda: (
            True
            if httpx.get(f"{MAILPIT_API_URL}/api/v1/messages", timeout=2.0).status_code
            == 200
            else None
        ),
    )
    wait_until(
        "SMS mock ready",
        lambda: (
            True
            if httpx.get(f"{SMS_MOCK_URL}/health", timeout=2.0).status_code == 200
            else None
        ),
    )

    verify_db_isolation()
    _, shared_seller_token = register_and_login(
        f"seller_{uuid.uuid4().hex[:8]}@example.com"
    )

    verify_scenario_1(shared_seller_token)
    verify_scenario_2(shared_seller_token)
    verify_scenario_3(shared_seller_token)
    verify_scenario_4(shared_seller_token)
    verify_scenario_5()
    verify_dlq_and_legacy_no_phone()
    verify_stage5_smtp_tls_and_errors()
    verify_stage5_twilio_error_split_metrics_and_logs(shared_seller_token)
    verify_stage5_dlq_tool_notifications()
    print("✅ All K4 isolated E2E scenarios passed!")


if __name__ == "__main__":
    main()
