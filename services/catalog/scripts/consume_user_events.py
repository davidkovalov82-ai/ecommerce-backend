"""CLI команда на Catalog за приемане на входящи потребителски събития от RabbitMQ."""

import argparse
import logging
import os
import signal
import sys
import threading
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.db import db
from app.heartbeat import DEFAULT_HEARTBEAT_PATH
from app.user_consumer import RabbitMQUserEventConsumer

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)s [%(name)s] %(message)s",
)


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Приемане на user.* събития от RabbitMQ в Catalog."
    )
    parser.add_argument("--once", action="store_true")
    parser.add_argument("--daemon", action="store_true")
    args = parser.parse_args()

    consumer = RabbitMQUserEventConsumer(
        session_factory=db.session,
        heartbeat_path=os.environ.get("WORKER_HEARTBEAT_PATH", DEFAULT_HEARTBEAT_PATH),
    )
    if args.once and not args.daemon:
        count = consumer.consume_available()
        print(f"User events consumed: {count}")
        return

    stop_event = threading.Event()

    def _stop(_signum: int, _frame: object) -> None:
        stop_event.set()

    signal.signal(signal.SIGTERM, _stop)
    signal.signal(signal.SIGINT, _stop)

    try:
        consumer.run(stop_event=stop_event)
    finally:
        db.close()


if __name__ == "__main__":
    main()
