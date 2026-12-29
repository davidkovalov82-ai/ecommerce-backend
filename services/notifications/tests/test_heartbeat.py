"""Тестове за heartbeat на Notifications worker-а."""

import threading
import time
from pathlib import Path
from unittest.mock import patch

from app.heartbeat import is_heartbeat_fresh, write_heartbeat
from app.worker import DeliveryWorker


def test_heartbeat_fresh_and_stale(tmp_path: Path) -> None:
    hb = tmp_path / "notifications_worker_heartbeat"
    assert not is_heartbeat_fresh(hb, max_age_seconds=120)
    write_heartbeat(hb)
    assert is_heartbeat_fresh(hb, max_age_seconds=120)
    hb.write_text(f"{time.time() - 200:.6f}", encoding="utf-8")
    assert not is_heartbeat_fresh(hb, max_age_seconds=120)


def test_delivery_worker_heartbeat_updates_on_empty_and_skips_on_error(
    tmp_path: Path,
) -> None:
    hb = tmp_path / "worker_hb"
    old_ts = time.time() - 200
    worker = DeliveryWorker(session_factory=lambda: None)  # type: ignore[arg-type]

    # 1. Празна опашка -> обновява heartbeat
    stop_event = threading.Event()

    def _empty_once(*, limit: int = 20):
        stop_event.set()
        return {"claimed": 0, "sent": 0, "retried": 0, "failed": 0, "stale": 0}

    with patch.object(worker, "process_once", side_effect=_empty_once):
        worker.run_loop(stop_event, poll_interval_seconds=0.01, heartbeat_path=str(hb))
    assert is_heartbeat_fresh(hb, max_age_seconds=10)

    # 2. Грешка -> не обновява стария heartbeat
    hb.write_text(f"{old_ts:.6f}", encoding="utf-8")
    stop_event2 = threading.Event()

    def _fail_once(*, limit: int = 20):
        stop_event2.set()
        raise RuntimeError("db down")

    with patch.object(worker, "process_once", side_effect=_fail_once):
        worker.run_loop(stop_event2, poll_interval_seconds=0.01, heartbeat_path=str(hb))
    assert not is_heartbeat_fresh(hb, max_age_seconds=10)
