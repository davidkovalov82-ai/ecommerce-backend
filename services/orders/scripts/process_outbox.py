"""CLI команда за публикуване на чакащите outbox събития към RabbitMQ."""

import argparse
import logging
import os
import signal
import sys
import time
from pathlib import Path

# Добавяне на корена на commerce към sys.path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.db import db
from app.heartbeat import DEFAULT_HEARTBEAT_PATH, write_heartbeat
from app.logging_config import configure_logging
from app.metrics import (
    init_worker_metrics,
    record_worker_cycle,
    refresh_outbox_metrics,
    resolve_worker_metrics_port,
    start_worker_metrics_server,
    stop_worker_metrics_server,
)
from app.modules.orders.outbox_processor import OutboxProcessor
from app.modules.orders.repository import OrderRepository

configure_logging("orders", "outbox")
logger = logging.getLogger(__name__)


def run_outbox_processing(limit: int = 50) -> dict[str, int]:
    """Обработва една партида чакащи outbox събития и връща статистика."""
    processor = OutboxProcessor(session_factory=db.session)
    try:
        return processor.process_pending_events(limit=limit)
    finally:
        processor.close()


def run_outbox_daemon(
    limit: int = 50,
    poll_interval: float = 1.0,
    heartbeat_path: str | None = None,
) -> None:
    """Непрекъснат цикъл за публикуване на outbox събития към RabbitMQ."""
    hb_path = heartbeat_path or os.environ.get(
        "WORKER_HEARTBEAT_PATH", DEFAULT_HEARTBEAT_PATH
    )
    stop_requested = False

    def _handle_stop(signum: int, _frame: object) -> None:
        nonlocal stop_requested
        stop_requested = True

    signal.signal(signal.SIGTERM, _handle_stop)
    signal.signal(signal.SIGINT, _handle_stop)

    processor = OutboxProcessor(session_factory=db.session)
    init_worker_metrics("orders", "outbox")
    metrics_server = start_worker_metrics_server(resolve_worker_metrics_port(9101))

    def _query_backlog(session: object) -> tuple[int, float]:
        return OrderRepository(session).get_outbox_backlog_stats()  # type: ignore[arg-type]

    try:
        refresh_outbox_metrics(db.session, "orders", _query_backlog)
        while not stop_requested:
            try:
                stats = processor.process_pending_events(limit=limit)
            except Exception:
                logger.exception("Orders outbox processing cycle failed")
                record_worker_cycle("orders", "outbox", success=False)
                refresh_outbox_metrics(db.session, "orders", _query_backlog)
                time.sleep(poll_interval)
                continue
            refresh_outbox_metrics(db.session, "orders", _query_backlog)
            if stats["failed"] == 0:
                write_heartbeat(hb_path)
                record_worker_cycle("orders", "outbox", success=True)
            else:
                record_worker_cycle("orders", "outbox", success=False)
            if stats["processed"] == 0 or stats["failed"] > 0:
                time.sleep(poll_interval)
    finally:
        stop_worker_metrics_server(metrics_server)
        processor.close()


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Публикуване на чакащите outbox събития от Commerce към RabbitMQ."
    )
    parser.add_argument(
        "--limit",
        type=int,
        default=50,
        help="Максимален брой събития в една партида (по подразбиране: 50)",
    )
    parser.add_argument(
        "--daemon",
        "--watch",
        action="store_true",
        dest="daemon",
        help="Работи в непрекъснат режим до получаване на SIGTERM/SIGINT",
    )
    parser.add_argument(
        "--poll-interval",
        type=float,
        default=1.0,
        help="Интервал на изчакване в секунди между проверките в daemon режим",
    )
    args = parser.parse_args()

    if args.daemon:
        run_outbox_daemon(limit=args.limit, poll_interval=args.poll_interval)
        return

    stats = run_outbox_processing(limit=args.limit)
    print(
        f"Outbox processing completed: "
        f"processed={stats['processed']}, "
        f"published={stats['published']}, "
        f"failed={stats['failed']}"
    )


if __name__ == "__main__":
    main()
