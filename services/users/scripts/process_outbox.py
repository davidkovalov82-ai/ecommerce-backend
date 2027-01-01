"""CLI команда за публикуване на чакащи събития от Users Outbox към RabbitMQ."""

import argparse
import logging
import os
import signal
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.config import get_worker_settings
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
from app.outbox_processor import OutboxProcessor
from app.repository import UserRepository
from app.service import (
    cleanup_expired_refresh_tokens_batches,
    cleanup_expired_sessions_batches,
)

configure_logging("users", "outbox")
logger = logging.getLogger(__name__)


def run_outbox_processing(limit: int = 50) -> dict[str, int]:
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
    hb_path = heartbeat_path or os.environ.get(
        "WORKER_HEARTBEAT_PATH", DEFAULT_HEARTBEAT_PATH
    )
    stop_requested = False

    def _handle_stop(signum: int, _frame: object) -> None:
        nonlocal stop_requested
        stop_requested = True

    signal.signal(signal.SIGTERM, _handle_stop)
    signal.signal(signal.SIGINT, _handle_stop)

    worker_settings = get_worker_settings()
    cleanup_batch_size = worker_settings.session_cleanup_batch_size
    cleanup_interval = worker_settings.session_cleanup_interval_seconds
    last_cleanup_at = time.monotonic() - cleanup_interval

    processor = OutboxProcessor(session_factory=db.session)
    init_worker_metrics("users", "outbox")
    metrics_server = start_worker_metrics_server(resolve_worker_metrics_port(9104))

    def _query_backlog(session: object) -> tuple[int, float]:
        return UserRepository(session).get_outbox_backlog_stats()  # type: ignore[arg-type]

    try:
        refresh_outbox_metrics(db.session, "users", _query_backlog)
        while not stop_requested:
            if cleanup_interval > 0 and (
                time.monotonic() - last_cleanup_at >= cleanup_interval
            ):
                last_cleanup_at = time.monotonic()
                try:
                    deleted = cleanup_expired_sessions_batches(
                        db.session,
                        batch_size=cleanup_batch_size,
                        max_batches=1,
                    )
                    deleted_tokens = cleanup_expired_refresh_tokens_batches(
                        db.session,
                        batch_size=cleanup_batch_size,
                        max_batches=1,
                    )
                    if deleted > 0 or deleted_tokens > 0:
                        logger.info(
                            "Cleaned up expired auth records: sessions=%s refresh_tokens=%s batch_size=%s",
                            deleted,
                            deleted_tokens,
                            cleanup_batch_size,
                        )
                except Exception:
                    logger.warning(
                        "Failed to clean up expired auth records",
                        exc_info=True,
                    )

            try:
                stats = processor.process_pending_events(limit=limit)
            except Exception:
                logger.exception("Users outbox processing cycle failed")
                record_worker_cycle("users", "outbox", success=False)
                refresh_outbox_metrics(db.session, "users", _query_backlog)
                time.sleep(poll_interval)
                continue
            refresh_outbox_metrics(db.session, "users", _query_backlog)
            if stats["failed"] == 0:
                write_heartbeat(hb_path)
                record_worker_cycle("users", "outbox", success=True)
            else:
                record_worker_cycle("users", "outbox", success=False)
            if stats["processed"] == 0 or stats["failed"] > 0:
                time.sleep(poll_interval)
    finally:
        stop_worker_metrics_server(metrics_server)
        processor.close()


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Публикуване на чакащите събития от Users Outbox към RabbitMQ."
    )
    parser.add_argument("--limit", type=int, default=50)
    parser.add_argument("--daemon", "--watch", action="store_true", dest="daemon")
    parser.add_argument("--poll-interval", type=float, default=1.0)
    parser.add_argument("--once", action="store_true")
    args = parser.parse_args()

    if args.daemon:
        run_outbox_daemon(limit=args.limit, poll_interval=args.poll_interval)
        return

    stats = run_outbox_processing(limit=args.limit)
    print(
        f"Users outbox events processed: {stats['processed']}, failed: {stats['failed']}"
    )


if __name__ == "__main__":
    main()
