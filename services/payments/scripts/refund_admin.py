"""Команда администратора для просмотра и безопасного ручного повтора возвратов Stripe.

Примеры:
    # Режим просмотра (по умолчанию, ничего не меняет в Stripe):
    python scripts/refund_admin.py
    python scripts/refund_admin.py --order-id 42 --json

    # Явный повтор после сверки состояния в Stripe (без создания второго возврата):
    python scripts/refund_admin.py --retry --order-id 42 --actor ops-admin --reason "Stripe outage resolved"
"""

from __future__ import annotations

import argparse
import json
import logging
import os
import sys
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.db import db
from app.logging_config import configure_logging
from app.repository import PaymentRepository
from app.service import PaymentService
from app.stripe_client import StripeClient

configure_logging("payments", "refund_admin")
for _handler in logging.getLogger().handlers:
    if isinstance(_handler, logging.StreamHandler):
        _handler.setStream(sys.stderr)


def _default_actor() -> str:
    return (
        os.environ.get("ADMIN_ACTOR")
        or os.environ.get("USER")
        or os.environ.get("LOGNAME")
        or "cli-admin"
    )[:128]


def _print_inspect(rows: list[dict[str, Any]], *, as_json: bool) -> None:
    if as_json:
        print(json.dumps({"items": rows, "count": len(rows)}, ensure_ascii=False))
        return
    if not rows:
        print("No refunds require attention.")
        return
    for row in rows:
        disc_reasons = [d["reason"] for d in row.get("discrepancies", [])]
        print(
            f"order_id={row['order_id']} refund_id={row['refund_id']} "
            f"status={row['status']} amount={row['amount_minor']} {row['currency']} "
            f"retries={row['retry_count']} age_s={row['age_seconds']} "
            f"stripe_refund_id={row['stripe_refund_id'] or '-'} "
            f"discrepancies={','.join(disc_reasons) or '-'}"
        )
        if row.get("last_error"):
            print(f"  last_error={row['last_error']}")


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Просмотр и безопасный ручной повтор возвратов Stripe (по умолчанию только просмотр)."
    )
    parser.add_argument("--order-id", type=int, default=None)
    parser.add_argument(
        "--all",
        action="store_true",
        help="Показать все возвраты, включая успешно завершённые без расхождений.",
    )
    parser.add_argument(
        "--retry",
        action="store_true",
        help="Выполнить сверку со Stripe и, если успешного/ожидающего возврата нет, безопасно повторить.",
    )
    parser.add_argument("--actor", type=str, default=None)
    parser.add_argument("--reason", type=str, default=None)
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args()

    actor = (args.actor or _default_actor()).strip()[:128]
    if not actor:
        parser.error("--actor must not be empty")

    if args.retry:
        if args.order_id is None:
            parser.error("--retry requires --order-id <ORDER_ID>")
        with db.session() as session:
            service = PaymentService(
                repository=PaymentRepository(session),
                session=session,
                stripe_client=StripeClient(),
            )
            result = service.admin_retry_refund(
                order_id=args.order_id,
                actor=actor,
                reason=args.reason,
            )
        if args.json:
            print(json.dumps(result, ensure_ascii=False))
        else:
            print(
                f"order_id={result['order_id']} refund_id={result.get('refund_id')} "
                f"outcome={result['outcome']} status={result.get('status')} "
                f"stripe_refund_id={result.get('stripe_refund_id') or '-'}"
            )
        return

    with db.session() as session:
        service = PaymentService(
            repository=PaymentRepository(session),
            session=session,
            stripe_client=StripeClient(),
        )
        rows = service.admin_inspect_refunds(
            actor=actor,
            order_id=args.order_id,
            include_all=args.all,
        )
    _print_inspect(rows, as_json=args.json)


if __name__ == "__main__":
    main()
