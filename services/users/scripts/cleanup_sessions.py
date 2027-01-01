"""CLI команда за изтриване на изтекли потребителски сесии на ограничени порции."""

import argparse
import logging
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.config import get_db_settings
from app.db import db
from app.logging_config import configure_logging
from app.service import cleanup_expired_sessions_batches

configure_logging("users", "session-cleanup")
logger = logging.getLogger(__name__)


def main() -> None:
    db_settings = get_db_settings()
    parser = argparse.ArgumentParser(
        description="Изтрива изтекли auth_sessions (и каскадно refresh_tokens) на ограничени порции."
    )
    parser.add_argument(
        "--batch-size",
        type=int,
        default=db_settings.session_cleanup_batch_size,
        help="Максимален брой изтрити сесии в една транзакция.",
    )
    parser.add_argument(
        "--max-batches",
        type=int,
        default=10,
        help="Максимален брой порции за едно изпълнение.",
    )
    args = parser.parse_args()

    deleted = cleanup_expired_sessions_batches(
        db.session,
        batch_size=args.batch_size,
        max_batches=args.max_batches,
    )
    logger.info(
        "Expired auth sessions cleanup completed: deleted=%s batch_size=%s max_batches=%s",
        deleted,
        args.batch_size,
        args.max_batches,
    )
    print(f"Expired auth sessions deleted: {deleted}")


if __name__ == "__main__":
    main()
