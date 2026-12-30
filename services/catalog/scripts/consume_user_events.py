"""CLI команда на Catalog за приемане на входящи потребителски събития от RabbitMQ."""

import argparse
import os
import signal
import sys
import threading
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.db import db
from app.heartbeat import DEFAULT_HEARTBEAT_PATH
from app.logging_config import configure_logging
from app.metrics import (
    init_worker_metrics,
    resolve_worker_metrics_port,
    start_worker_metrics_server,
    stop_worker_metrics_server,
)
from app.user_consumer import RabbitMQUserEventConsumer

configure_logging("catalog", "user-consumer")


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

    init_worker_metrics("catalog", "user-consumer")
    metrics_server = start_worker_metrics_server(resolve_worker_metrics_port(9105))
    try:
        consumer.run(stop_event=stop_event)
    finally:
        stop_worker_metrics_server(metrics_server)
        db.close()


if __name__ == "__main__":
    main()
