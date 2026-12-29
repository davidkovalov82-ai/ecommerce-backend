"""Тестове за /health, /health/live, /health/ready и heartbeat на Payments."""

import os
import time
from pathlib import Path
from unittest.mock import MagicMock, patch

from fastapi.testclient import TestClient
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import Session

from app.dependencies import get_db_session
from app.heartbeat import is_heartbeat_fresh, write_heartbeat
from app.main import app


def test_health_endpoints_ok(db_session: Session) -> None:
    def override_session():
        yield db_session

    app.dependency_overrides[get_db_session] = override_session
    try:
        with TestClient(app) as tc:
            assert tc.get("/health").status_code == 200
            assert tc.get("/health/live").json() == {"status": "ok"}
            ready = tc.get("/health/ready")
            assert ready.status_code == 200
            assert ready.json() == {"status": "ok", "database": "ok"}
    finally:
        app.dependency_overrides.clear()


def test_health_ready_returns_503_when_db_unavailable() -> None:
    broken_session = MagicMock()
    broken_session.execute.side_effect = OperationalError(
        "SELECT 1", {}, Exception("down")
    )

    def override_broken_session():
        yield broken_session

    app.dependency_overrides[get_db_session] = override_broken_session
    try:
        with TestClient(app) as tc:
            assert tc.get("/health/live").status_code == 200
            ready = tc.get("/health/ready")
            assert ready.status_code == 503
            assert ready.json()["detail"] == {
                "status": "unavailable",
                "database": "unavailable",
            }
    finally:
        app.dependency_overrides.clear()


def test_heartbeat_fresh_and_stale(tmp_path: Path) -> None:
    hb = tmp_path / "worker_heartbeat"
    assert not is_heartbeat_fresh(hb, max_age_seconds=60)
    write_heartbeat(hb)
    assert is_heartbeat_fresh(hb, max_age_seconds=60)
    hb.write_text(f"{time.time() - 120:.6f}", encoding="utf-8")
    assert not is_heartbeat_fresh(hb, max_age_seconds=60)


def test_outbox_daemon_heartbeat_behavior(tmp_path: Path) -> None:
    from scripts import process_outbox

    hb = tmp_path / "outbox_hb"
    old_ts = time.time() - 120

    class DummyProcessor:
        def __init__(self, stats_list):
            self._stats = list(stats_list)

        def process_pending_events(self, limit: int = 50):
            val = self._stats.pop(0)
            if isinstance(val, Exception):
                raise val
            return val

        def close(self) -> None:
            pass

    def _stop_after_one(_seconds: float) -> None:
        os.kill(os.getpid(), 15)

    proc_ok = DummyProcessor([{"processed": 0, "published": 0, "failed": 0}])
    with (
        patch.object(process_outbox, "OutboxProcessor", return_value=proc_ok),
        patch.object(process_outbox.time, "sleep", side_effect=_stop_after_one),
    ):
        process_outbox.run_outbox_daemon(poll_interval=0.01, heartbeat_path=str(hb))
    assert is_heartbeat_fresh(hb, max_age_seconds=10)

    hb.write_text(f"{old_ts:.6f}", encoding="utf-8")
    proc_fail = DummyProcessor([{"processed": 1, "published": 0, "failed": 1}])
    with (
        patch.object(process_outbox, "OutboxProcessor", return_value=proc_fail),
        patch.object(process_outbox.time, "sleep", side_effect=_stop_after_one),
    ):
        process_outbox.run_outbox_daemon(poll_interval=0.01, heartbeat_path=str(hb))
    assert not is_heartbeat_fresh(hb, max_age_seconds=10)
