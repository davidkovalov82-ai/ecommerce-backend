#!/usr/bin/env python3
"""Единая команда для просмотра и безопасной повторной отправки сообщений из RabbitMQ DLQ.

Примеры:
    # Только просмотр (по умолчанию, ничего не удаляется из DLQ):
    python scripts/dlq_tool.py --queue notifications --limit 10

    # Повторная отправка с явным флагом и лимитом (удаляет из DLQ только после confirms):
    python scripts/dlq_tool.py --queue catalog --replay --limit 5 --set occurred_at=2026-12-30T12:00:00Z
"""

from __future__ import annotations

import argparse
import datetime
import json
import os
import re
import sys
from typing import Any

import pika
import pika.exceptions

QUEUE_ALIASES: dict[str, tuple[str, str]] = {
    "notifications": ("notifications.events.dlq", "notifications.events"),
    "payments": ("commerce.payment_events.dlq", "commerce.payment_events"),
    "catalog": ("catalog.user_events.dlq", "catalog.user_events"),
}

_EMAIL_RE = re.compile(
    r"(?<![A-Za-z0-9._%+-])([A-Za-z0-9._%+-])([A-Za-z0-9._%+-]*)@([A-Za-z0-9.-]+\.[A-Za-z]{2,})(?![A-Za-z0-9.-])"
)
_PHONE_RE = re.compile(r"(?<!\w)(\+\d[\d\s\-()]{5,17}\d)(?!\w)")
_BEARER_RE = re.compile(r"(?i)\b(Bearer)\s+[A-Za-z0-9._~+/=-]+")
_JWT_RE = re.compile(r"\beyJ[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}\b")
_STRIPE_KEY_RE = re.compile(
    r"\b(?:sk|pk|rk)_(?:live|test)_[A-Za-z0-9]{6,}\b|\bwhsec_[A-Za-z0-9_]{6,}\b"
)
_CARD_RE = re.compile(r"(?<!\d)(?:\d[ -]?){12,18}\d(?!\d)")

_SENSITIVE_KEYS = frozenset(
    {
        "customer_email",
        "email",
        "customer_phone",
        "phone",
        "recipient_name",
        "address_line1",
        "address_line2",
        "password",
        "current_password",
        "new_password",
        "token",
        "access_token",
        "refresh_token",
        "reset_token",
        "auth_token",
        "secret",
        "api_key",
        "client_secret",
        "authorization",
        "stripe-signature",
        "card_number",
        "pan",
        "cvv",
        "cvc",
    }
)


def _luhn_valid(digits: str) -> bool:
    if not (13 <= len(digits) <= 19) or not digits.isdigit():
        return False
    total = 0
    for idx, ch in enumerate(digits[::-1]):
        n = int(ch)
        if idx % 2 == 1:
            n *= 2
            if n > 9:
                n -= 9
        total += n
    return total % 10 == 0


def mask_text(text: str) -> str:
    """Маскирует email, телефоны, токены, ключи и номера карт в произвольной строке."""
    out = _BEARER_RE.sub(r"\1 [REDACTED]", text)
    out = _JWT_RE.sub("[REDACTED_JWT]", out)
    out = _STRIPE_KEY_RE.sub("[REDACTED_STRIPE_KEY]", out)
    out = _EMAIL_RE.sub(lambda m: f"{m.group(1)}***@{m.group(3)}", out)

    def _mask_phone(match: re.Match[str]) -> str:
        digits = re.sub(r"\D", "", match.group(1))
        if len(digits) < 6:
            return "***"
        return f"+{digits[:2]}***{digits[-2:]}"

    def _mask_card(match: re.Match[str]) -> str:
        digits = re.sub(r"\D", "", match.group(0))
        if _luhn_valid(digits):
            return f"[REDACTED_CARD_****{digits[-4:]}]"
        return match.group(0)

    out = _PHONE_RE.sub(_mask_phone, out)
    out = _CARD_RE.sub(_mask_card, out)
    return out


def mask_payload(value: Any) -> Any:
    """Рекурсивно маскирует чувствительные поля и строки в JSON-объекте."""
    if isinstance(value, dict):
        masked: dict[str, Any] = {}
        for k, v in value.items():
            key_lower = str(k).lower()
            if key_lower in ("customer_email", "email") and isinstance(v, str):
                masked[str(k)] = mask_text(v) if "@" in v else "[REDACTED]"
            elif key_lower in ("customer_phone", "phone") and isinstance(v, str):
                digits = re.sub(r"\D", "", v)
                masked[str(k)] = (
                    f"+{digits[:2]}***{digits[-2:]}" if len(digits) >= 6 else "***"
                )
            elif key_lower in _SENSITIVE_KEYS:
                masked[str(k)] = "[REDACTED]"
            else:
                masked[str(k)] = mask_payload(v)
        return masked
    if isinstance(value, list):
        return [mask_payload(item) for item in value]
    if isinstance(value, (bytes, bytearray)):
        return mask_text(value.decode("utf-8", errors="replace"))
    if isinstance(value, (datetime.datetime, datetime.date)):
        return value.isoformat()
    if isinstance(value, str):
        return mask_text(value)
    return value


def resolve_queues(
    queue_arg: str,
    target_queue_arg: str | None,
    *,
    require_target: bool = True,
) -> tuple[str, str]:
    """Определяет (dlq_queue, target_queue) по алиасу или явному имени очереди."""
    if queue_arg in QUEUE_ALIASES:
        dlq_queue, default_target = QUEUE_ALIASES[queue_arg]
        return dlq_queue, target_queue_arg or default_target
    if target_queue_arg:
        return queue_arg, target_queue_arg
    if queue_arg.endswith(".dlq"):
        return queue_arg, queue_arg.removesuffix(".dlq")
    if not require_target:
        return queue_arg, ""
    raise ValueError(
        f"Cannot infer target queue for {queue_arg!r}; specify --target-queue explicitly"
    )


def parse_set_overrides(raw_overrides: list[str]) -> dict[str, str]:
    """Разбирает аргументы вида KEY=VALUE для точечной правки JSON при replay."""
    overrides: dict[str, str] = {}
    for item in raw_overrides:
        if "=" not in item:
            raise ValueError(f"Invalid --set value {item!r}; expected KEY=VALUE")
        key, val = item.split("=", 1)
        key = key.strip()
        if not key:
            raise ValueError(f"Invalid empty key in --set {item!r}")
        overrides[key] = val
    return overrides


def _format_body_for_display(body: bytes) -> Any:
    text = body.decode("utf-8", errors="replace")
    try:
        parsed = json.loads(text)
    except ValueError:
        return mask_text(text[:500])
    return mask_payload(parsed)


def _apply_overrides(body: bytes, overrides: dict[str, str]) -> bytes:
    if not overrides:
        return body
    try:
        parsed = json.loads(body.decode("utf-8"))
    except (UnicodeDecodeError, ValueError) as exc:
        raise ValueError("Cannot apply --set overrides to non-JSON payload") from exc
    if not isinstance(parsed, dict):
        raise TypeError("Cannot apply --set overrides to non-object JSON payload")
    for key, val in overrides.items():
        parsed[key] = val
    return json.dumps(parsed, ensure_ascii=False).encode("utf-8")


def _extract_headers(properties: Any) -> dict[str, Any]:
    raw = getattr(properties, "headers", None)
    if not isinstance(raw, dict):
        return {}
    return dict(raw)


def _sanitize_headers(headers: dict[str, Any]) -> dict[str, Any]:
    safe: dict[str, Any] = {}
    for k, v in headers.items():
        key_str = str(k)
        if key_str.lower() in _SENSITIVE_KEYS:
            safe[key_str] = "[REDACTED]"
        elif isinstance(v, (bytes, bytearray)):
            safe[key_str] = mask_text(v.decode("utf-8", errors="replace"))
        elif isinstance(v, str):
            safe[key_str] = mask_text(v)
        else:
            safe[key_str] = mask_payload(v)
    return safe


def inspect_dlq(
    channel: Any,
    dlq_queue: str,
    *,
    limit: int,
) -> list[dict[str, Any]]:
    """Читает до limit сообщений из DLQ БЕЗ подтверждения (сообщения остаются в очереди)."""
    items: list[dict[str, Any]] = []
    for _ in range(limit):
        method, properties, body = channel.basic_get(queue=dlq_queue, auto_ack=False)
        if method is None:
            break
        headers = _extract_headers(properties)
        items.append(
            {
                "delivery_tag": getattr(method, "delivery_tag", None),
                "message_id": getattr(properties, "message_id", None),
                "type": getattr(properties, "type", None),
                "headers": _sanitize_headers(headers),
                "body": _format_body_for_display(body),
            }
        )
    # Намеренно не вызываем basic_ack; закрытие канала возвращает сообщения обратно в DLQ
    return items


def replay_dlq(
    consume_channel: Any,
    publish_channel: Any,
    dlq_queue: str,
    target_queue: str,
    *,
    limit: int,
    overrides: dict[str, str] | None = None,
) -> dict[str, Any]:
    """Переотправляет до limit сообщений из DLQ в целевую очередь с confirm перед ack."""
    publish_channel.confirm_delivery()
    replayed_items: list[dict[str, Any]] = []
    active_overrides = overrides or {}

    for _ in range(limit):
        method, properties, body = consume_channel.basic_get(
            queue=dlq_queue, auto_ack=False
        )
        if method is None:
            break

        out_body = _apply_overrides(body, active_overrides)
        headers = _extract_headers(properties)
        headers["x-dlq-replayed"] = True

        out_props = pika.BasicProperties(
            delivery_mode=pika.DeliveryMode.Persistent,
            content_type=getattr(properties, "content_type", None)
            or "application/json",
            message_id=getattr(properties, "message_id", None),
            type=getattr(properties, "type", None),
            headers=headers,
        )

        # Публикуем с publisher confirm и mandatory=True; ack в DLQ — ТОЛЬКО после успеха!
        publish_channel.basic_publish(
            exchange="",
            routing_key=target_queue,
            body=out_body,
            properties=out_props,
            mandatory=True,
        )
        consume_channel.basic_ack(delivery_tag=method.delivery_tag)
        replayed_items.append(
            {
                "message_id": out_props.message_id,
                "type": out_props.type,
                "headers": _sanitize_headers(headers),
                "body": _format_body_for_display(out_body),
            }
        )

    return {
        "dlq_queue": dlq_queue,
        "target_queue": target_queue,
        "replayed": len(replayed_items),
        "messages": replayed_items,
    }


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Просмотр (по умолчанию) и безопасная повторная отправка сообщений из RabbitMQ DLQ."
    )
    parser.add_argument(
        "--queue",
        required=True,
        help="Алиас (notifications, payments, catalog) или точное имя DLQ очереди.",
    )
    parser.add_argument(
        "--target-queue",
        default=None,
        help="Целевая очередь для --replay (по умолчанию определяется автоматически).",
    )
    parser.add_argument(
        "--limit",
        type=int,
        default=10,
        help="Максимальное число сообщений за один запуск (по умолчанию: 10).",
    )
    parser.add_argument(
        "--replay",
        action="store_true",
        help="Явный режим повторной отправки из DLQ в целевую очередь.",
    )
    parser.add_argument(
        "--set",
        dest="overrides",
        action="append",
        default=[],
        metavar="KEY=VALUE",
        help="Точечная замена поля верхнего уровня JSON при --replay (можно указывать несколько раз).",
    )
    parser.add_argument(
        "--json",
        action="store_true",
        dest="as_json",
        help="Вывести результат в виде JSON (с маскированием ПДн).",
    )
    parser.add_argument("--host", default=os.environ.get("RABBITMQ_HOST", "127.0.0.1"))
    parser.add_argument(
        "--port",
        type=int,
        default=int(os.environ.get("RABBITMQ_PORT", "5672")),
    )
    parser.add_argument("--user", default=os.environ.get("RABBITMQ_USER", "guest"))
    parser.add_argument(
        "--password", default=os.environ.get("RABBITMQ_PASSWORD", "guest")
    )
    parser.add_argument("--vhost", default=os.environ.get("RABBITMQ_VHOST", "/"))
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    if args.limit < 1:
        parser.error("--limit must be >= 1")
    if args.overrides and not args.replay:
        parser.error("--set can only be used together with --replay")

    dlq_queue, target_queue = resolve_queues(
        args.queue, args.target_queue, require_target=args.replay
    )
    overrides = parse_set_overrides(args.overrides)

    credentials = pika.PlainCredentials(args.user, args.password)
    params = pika.ConnectionParameters(
        host=args.host,
        port=args.port,
        virtual_host=args.vhost,
        credentials=credentials,
        socket_timeout=5.0,
        connection_attempts=1,
    )
    connection = pika.BlockingConnection(params)
    try:
        consume_ch = connection.channel()
        if not args.replay:
            messages = inspect_dlq(consume_ch, dlq_queue, limit=args.limit)
            result: dict[str, Any] = {
                "mode": "inspect",
                "dlq_queue": dlq_queue,
                "count": len(messages),
                "messages": messages,
            }
        else:
            publish_ch = connection.channel()
            result = {
                "mode": "replay",
                **replay_dlq(
                    consume_ch,
                    publish_ch,
                    dlq_queue,
                    target_queue,
                    limit=args.limit,
                    overrides=overrides,
                ),
            }
    except (
        pika.exceptions.AMQPError,
        OSError,
        TimeoutError,
        ValueError,
        TypeError,
    ) as exc:
        print(f"ERROR: {type(exc).__name__}: {mask_text(str(exc))}", file=sys.stderr)
        return 1
    finally:
        if connection.is_open:
            connection.close()

    if args.as_json:
        print(json.dumps(result, ensure_ascii=False, indent=2, default=str))
    else:
        if result["mode"] == "inspect":
            print(
                f"DLQ inspect: queue={dlq_queue} shown={result['count']} (messages remain in DLQ)"
            )
            for idx, msg in enumerate(result["messages"], start=1):
                print(
                    f"[{idx}] message_id={msg['message_id']} type={msg['type']} "
                    f"headers={json.dumps(msg['headers'], ensure_ascii=False, default=str)} "
                    f"body={json.dumps(msg['body'], ensure_ascii=False, default=str)}"
                )
        else:
            print(
                f"DLQ replay: {dlq_queue} -> {target_queue} replayed={result['replayed']}"
            )
            for idx, msg in enumerate(result["messages"], start=1):
                print(
                    f"[{idx}] replayed message_id={msg['message_id']} type={msg['type']} "
                    f"body={json.dumps(msg['body'], ensure_ascii=False, default=str)}"
                )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
