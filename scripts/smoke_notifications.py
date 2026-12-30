#!/usr/bin/env python3
"""Ручной smoke-скрипт для проверки настоящих SMTP/Twilio провайдеров в staging.

НЕ запускается в pytest и CI. Не запрашивает и не выводит ключи/пароли.

Примеры:
    # Проверка SMTP (берёт SMTP_HOST, SMTP_PORT, SMTP_FROM, SMTP_SECURITY, SMTP_USERNAME, SMTP_PASSWORD, SMTP_CA_FILE):
    uv run --locked --directory services/notifications python ../../scripts/smoke_notifications.py email --to you@example.com

    # Проверка Twilio (берёт SMS_MODE, SMS_API_BASE_URL, SMS_ACCOUNT_SID, SMS_AUTH_TOKEN, SMS_FROM_NUMBER):
    uv run --locked --directory services/notifications python ../../scripts/smoke_notifications.py sms --to +359888123456
"""

from __future__ import annotations

import argparse
import os
import re
import sys
import uuid
from pathlib import Path
from typing import Literal

_NOTIFICATIONS_DIR = (
    Path(__file__).resolve().parent.parent / "services" / "notifications"
)
if str(_NOTIFICATIONS_DIR) not in sys.path:
    sys.path.insert(0, str(_NOTIFICATIONS_DIR))

from app.email_sender import EmailDeliveryError, EmailSender
from app.sms_sender import SmsDeliveryError, TwilioSmsProvider


def _mask_email(addr: str) -> str:
    local, sep, domain = addr.partition("@")
    if not sep or not local:
        return "***"
    return f"{local[0]}***@{domain}"


def _mask_phone(phone: str) -> str:
    digits = re.sub(r"\D", "", phone)
    if len(digits) < 6:
        return "***"
    return f"+{digits[:2]}***{digits[-2:]}"


def _send_email_smoke(to_email: str) -> int:
    if "@" not in to_email or to_email.startswith("@") or to_email.endswith("@"):
        print("ERROR: --to must be a valid email address", file=sys.stderr)
        return 2

    raw_security = os.environ.get("SMTP_SECURITY", "none").strip().lower()
    if raw_security not in ("none", "starttls", "tls"):
        print(
            f"ERROR: Unsupported SMTP_SECURITY={raw_security!r}; use none, starttls, or tls",
            file=sys.stderr,
        )
        return 2
    security: Literal["none", "starttls", "tls"] = raw_security  # type: ignore[assignment]

    sender = EmailSender(
        host=os.environ.get("SMTP_HOST", "localhost"),
        port=int(os.environ.get("SMTP_PORT", "1025")),
        from_email=os.environ.get("SMTP_FROM", "noreply@example.com"),
        timeout=float(os.environ.get("SMTP_TIMEOUT_SECONDS", "10.0")),
        security=security,
        username=os.environ.get("SMTP_USERNAME", ""),
        password=os.environ.get("SMTP_PASSWORD", ""),
        ca_file=os.environ.get("SMTP_CA_FILE") or None,
    )
    sender.send_test_email(
        to_email=to_email.strip(),
        subject="Ecommerce Backend Smoke Test",
        body="Manual SMTP smoke test sent successfully.",
    )
    print(
        f"OK: Smoke email sent to {_mask_email(to_email)} "
        f"(security={security}, host={sender.host}, port={sender.port})"
    )
    return 0


def _send_sms_smoke(to_phone: str, *, allow_test_mode: bool) -> int:
    cleaned = to_phone.strip()
    if not re.fullmatch(r"\+\d{7,15}", cleaned):
        print(
            "ERROR: --to must be an E.164 phone number (for example +359888123456)",
            file=sys.stderr,
        )
        return 2

    mode_raw = os.environ.get("SMS_MODE", "test").strip().lower()
    if mode_raw not in ("test", "live"):
        print(
            f"ERROR: Unsupported SMS_MODE={mode_raw!r}; use live or test",
            file=sys.stderr,
        )
        return 2
    if mode_raw != "live" and not allow_test_mode:
        print(
            "ERROR: SMS_MODE is not 'live'. Set SMS_MODE=live with Twilio env vars, "
            "or pass --allow-test-mode for a non-billable dry run.",
            file=sys.stderr,
        )
        return 2

    provider = TwilioSmsProvider(
        mode=mode_raw,  # type: ignore[arg-type]
        api_base_url=os.environ.get("SMS_API_BASE_URL", ""),
        account_sid=os.environ.get("SMS_ACCOUNT_SID", ""),
        auth_token=os.environ.get("SMS_AUTH_TOKEN", ""),
        from_number=os.environ.get("SMS_FROM_NUMBER", ""),
        timeout=float(os.environ.get("SMS_TIMEOUT_SECONDS", "10.0")),
    )
    result = provider.send_sms(
        to_phone=cleaned,
        message="Ecommerce Backend manual SMS smoke test.",
        idempotency_key=f"smoke:{uuid.uuid4().hex}",
    )
    print(
        f"OK: Smoke SMS submitted to {_mask_phone(cleaned)} "
        f"(provider={result.provider}, status={result.status}, id={result.provider_message_id})"
    )
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Ручной smoke-тест отправки одного письма (SMTP) или SMS (Twilio)."
    )
    sub = parser.add_subparsers(dest="channel", required=True)

    email_p = sub.add_parser("email", help="Отправить одно тестовое письмо через SMTP.")
    email_p.add_argument("--to", required=True, help="Явный email получателя.")

    sms_p = sub.add_parser("sms", help="Отправить одно тестовое SMS через Twilio.")
    sms_p.add_argument("--to", required=True, help="Явный номер получателя (E.164).")
    sms_p.add_argument(
        "--allow-test-mode",
        action="store_true",
        help="Разрешить запуск в SMS_MODE=test (без реальной отправки в Twilio).",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        if args.channel == "email":
            return _send_email_smoke(args.to)
        return _send_sms_smoke(args.to, allow_test_mode=args.allow_test_mode)
    except (EmailDeliveryError, SmsDeliveryError, ValueError) as exc:
        print(f"ERROR: {type(exc).__name__}: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
