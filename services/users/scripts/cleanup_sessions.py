"""CLI команда за изтриване на изтекли потребителски сесии на ограничени порции."""

import argparse
import logging
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.config import get_db_settings
from app.db import db
from app.logging_config import configure_logging
from app.service import (
    cleanup_expired_refresh_tokens_batches,
    cleanup_expired_sessions_batches,
)

configure_logging("users", "session-cleanup")
logger = logging.getLogger(__name__)


def main() -> None:
    db_settings = get_db_settings()
    parser = argparse.ArgumentParser(
        description="Изтрива изтекли auth_sessions и refresh_tokens на ограничени порции."
    )
    parser.add_argument(
        "--batch-size",
        type=int,
        default=db_settings.session_cleanup_batch_size,
        help="Максимален брой изтрити записи в една транзакция.",
    )
    parser.add_argument(
        "--max-batches",
        type=int,
        default=10,
        help="Максимален брой порции за едно изпълнение.",
    )
    args = parser.parse_args()

    deleted_sessions = cleanup_expired_sessions_batches(
        db.session,
        batch_size=args.batch_size,
        max_batches=args.max_batches,
    )
    deleted_tokens = cleanup_expired_refresh_tokens_batches(
        db.session,
        batch_size=args.batch_size,
        max_batches=args.max_batches,
    )
    logger.info(
        "Expired auth cleanup completed: sessions=%s refresh_tokens=%s batch_size=%s max_batches=%s",
        deleted_sessions,
        deleted_tokens,
        args.batch_size,
        args.max_batches,
    )
    print(
        f"Expired auth sessions deleted: {deleted_sessions}, "
        f"expired refresh tokens deleted: {deleted_tokens}"
    )


if __name__ == "__main__":
    main()
