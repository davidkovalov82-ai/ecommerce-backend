"""Общие константы и вспомогательные функции для изолированных E2E-скриптов."""

from __future__ import annotations

import hashlib
import hmac
import json
import os
import subprocess
import time
from collections.abc import Callable, Sequence
from pathlib import Path
from typing import Any

import httpx

ROOT_DIR = Path(__file__).resolve().parent.parent
E2E_ENV_FILE = os.environ.get("COMPOSE_ENV_FILE", str(ROOT_DIR / "e2e.env"))
E2E_BASE_COMPOSE = os.environ.get("COMPOSE_BASE_FILE", str(ROOT_DIR / "compose.yaml"))
E2E_OVERLAY_COMPOSE = os.environ.get("COMPOSE_FILE", str(ROOT_DIR / "compose.e2e.yaml"))

GATEWAY_URL = os.environ.get("GATEWAY_URL", "http://127.0.0.1:58000")
PAYMENTS_API_URL = os.environ.get("PAYMENTS_API_URL", "http://127.0.0.1:58001")
USERS_API_URL = os.environ.get("USERS_API_URL", "http://127.0.0.1:58002")
CATALOG_API_URL = os.environ.get("CATALOG_API_URL", "http://127.0.0.1:58003")
CART_API_URL = os.environ.get("CART_API_URL", "http://127.0.0.1:58004")
ORDERS_API_URL = os.environ.get("ORDERS_API_URL", "http://127.0.0.1:58005")
MAILPIT_API_URL = os.environ.get("MAILPIT_API_URL", "http://127.0.0.1:58025")
SMS_MOCK_URL = os.environ.get("SMS_MOCK_URL", "http://127.0.0.1:58080")
STRIPE_MOCK_URL = os.environ.get("STRIPE_MOCK_URL", "http://127.0.0.1:58081")
RABBITMQ_MGMT_URL = os.environ.get("RABBITMQ_MGMT_URL", "http://127.0.0.1:55673")

STRIPE_WEBHOOK_SECRET = os.environ.get(
    "STRIPE_WEBHOOK_SECRET",
    "whsec_k4_e2e_secret_stripe_commerce_32_bytes_ok",
)

ORDERS_DSN = os.environ.get(
    "ORDERS_DSN",
    "postgresql://commerce_app:commerce_app@127.0.0.1:55432/commerce",
)
USERS_DSN = os.environ.get(
    "USERS_DSN",
    "postgresql://users_app:users_app@127.0.0.1:55432/users",
)
CATALOG_DSN = os.environ.get(
    "CATALOG_DSN",
    "postgresql://catalog_app:catalog_app@127.0.0.1:55432/catalog",
)
CART_DSN = os.environ.get(
    "CART_DSN",
    "postgresql://cart_app:cart_app@127.0.0.1:55432/cart",
)
PAYMENTS_DSN = os.environ.get(
    "PAYMENTS_DSN",
    "postgresql://payments_app:payments_app@127.0.0.1:55432/payments",
)
NOTIFICATIONS_DSN = os.environ.get(
    "NOTIFICATIONS_DSN",
    "postgresql://notifications_app:notifications_app@127.0.0.1:55432/notifications",
)

DEFAULT_SHIPPING_ADDRESS = {
    "recipient_name": "Иван Петров",
    "phone": "+359888100200",
    "country_code": "BG",
    "city": "Sofia",
    "postal_code": "1000",
    "address_line1": "ul. Graf Ignatiev 10",
}


def compose_cmd(
    project_name: str,
    *args: str,
    extra_files: Sequence[str] = (),
    capture_output: bool = False,
) -> subprocess.CompletedProcess[str]:
    """Выполняет docker compose с e2e.env, compose.yaml, compose.e2e.yaml и доп. файлами."""
    cmd = [
        "docker",
        "compose",
        "-p",
        project_name,
        "--env-file",
        E2E_ENV_FILE,
        "-f",
        E2E_BASE_COMPOSE,
        "-f",
        E2E_OVERLAY_COMPOSE,
    ]
    for extra in extra_files:
        cmd.extend(["-f", extra])
    cmd.extend(args)
    return subprocess.run(
        cmd,
        cwd=ROOT_DIR,
        capture_output=capture_output,
        text=True,
        check=True,
    )


def wait_until[T](
    description: str,
    predicate: Callable[[], T | None],
    *,
    timeout_seconds: float = 40.0,
    poll_interval: float = 0.25,
) -> T:
    """Изчаква условие с краен таймаут."""
    deadline = time.monotonic() + timeout_seconds
    last_error: Exception | None = None
    while time.monotonic() < deadline:
        try:
            result = predicate()
            if result:
                return result
        except Exception as exc:  # noqa: BLE001
            last_error = exc
        time.sleep(poll_interval)
    suffix = f" (last error: {last_error})" if last_error else ""
    raise AssertionError(f"Timeout waiting for: {description}{suffix}")


def wait_for_http_ok(
    endpoints: Sequence[tuple[str, str]],
    *,
    timeout_seconds: float = 45.0,
    poll_interval: float = 0.5,
) -> None:
    """Ожидает HTTP 200 от всех переданных (label, url)."""

    def _all_ok() -> bool:
        for _label, url in endpoints:
            if httpx.get(url, timeout=2.0).status_code != 200:
                return False
        return True

    names = ", ".join(label for label, _url in endpoints)
    wait_until(
        f"HTTP endpoints ready ({names})",
        _all_ok,
        timeout_seconds=timeout_seconds,
        poll_interval=poll_interval,
    )


def register_and_login(
    email: str,
    password: str = "VeryStrongPassword123!",
    *,
    gateway_url: str = GATEWAY_URL,
    client: httpx.Client | None = None,
    timeout: float = 10.0,
) -> tuple[int, str]:
    """Регистрирует пользователя через Gateway и возвращает (user_id, access_token)."""
    post = client.post if client is not None else httpx.post
    kwargs: dict[str, Any] = {} if client is not None else {"timeout": timeout}

    reg = post(
        f"{gateway_url}/users",
        json={"email": email, "password": password},
        **kwargs,
    )
    assert reg.status_code == 201, f"Register failed ({reg.status_code}): {reg.text}"
    user_id = reg.json()["id"]

    login = post(
        f"{gateway_url}/auth/login",
        json={"email": email, "password": password},
        **kwargs,
    )
    assert login.status_code == 200, f"Login failed ({login.status_code}): {login.text}"
    return user_id, login.json()["access_token"]


def sign_stripe_payload(
    payload: bytes,
    secret: str = STRIPE_WEBHOOK_SECRET,
) -> str:
    """Формирует заголовок Stripe-Signature (HMAC-SHA256)."""
    ts = int(time.time())
    signed = f"{ts}.".encode() + payload
    digest = hmac.new(secret.encode("utf-8"), signed, hashlib.sha256).hexdigest()
    return f"t={ts},v1={digest}"


def sign_stripe_event(
    event_dict: dict[str, Any],
    secret: str = STRIPE_WEBHOOK_SECRET,
) -> tuple[bytes, str]:
    """Сериализует Stripe-событие и возвращает (payload_bytes, signature_header)."""
    payload = json.dumps(event_dict).encode("utf-8")
    return payload, sign_stripe_payload(payload, secret=secret)
