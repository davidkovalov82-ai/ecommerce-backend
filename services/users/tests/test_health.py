"""Тестове за health и heartbeat на Users."""

import os
import time
from pathlib import Path
from unittest.mock import MagicMock, patch

from fastapi.testclient import TestClient
from sqlalchemy.exc import OperationalError

from app.dependencies import get_db_session
from app.heartbeat import is_heartbeat_fresh, write_heartbeat
from app.main import app


def test_health_check_returns_ok(client: TestClient) -> None:
    """Проверка, че /health връща 200 OK и потвърждава връзката с базата данни."""
    response = client.get("/health")
    assert response.status_code == 200
    assert response.json() == {
        "status": "ok",
        "database": "ok",
    }


def test_health_live_returns_ok(client: TestClient) -> None:
    """Liveness връща 200 OK без зависимост от базата данни."""
    response = client.get("/health/live")
    assert response.status_code == 200
    assert response.json() == {"status": "ok"}


def test_health_ready_returns_ok_when_db_available(client: TestClient) -> None:
    """Readiness връща 200 OK при достъпна база данни."""
    response = client.get("/health/ready")
    assert response.status_code == 200
    assert response.json() == {"status": "ok", "database": "ok"}


def test_health_ready_returns_503_when_db_unavailable() -> None:
    """Readiness връща 503 при срив на БД, докато /health/live остава 200."""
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
    """Heartbeat файлът е свеж след запис и остарява след прага."""
    hb = tmp_path / "worker_heartbeat"
    assert not is_heartbeat_fresh(hb, max_age_seconds=60)
    write_heartbeat(hb)
    assert is_heartbeat_fresh(hb, max_age_seconds=60)
    hb.write_text(f"{time.time() - 120:.6f}", encoding="utf-8")
    assert not is_heartbeat_fresh(hb, max_age_seconds=60)


def test_outbox_daemon_heartbeat_behavior(tmp_path: Path) -> None:
    """Heartbeat се обновява при празна опашка, но НЕ при грешка."""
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

    # 1. Празна опашка -> heartbeat се записва
    proc_ok = DummyProcessor([{"processed": 0, "failed": 0}])
    with (
        patch.object(process_outbox, "OutboxProcessor", return_value=proc_ok),
        patch.object(process_outbox.time, "sleep", side_effect=_stop_after_one),
    ):
        process_outbox.run_outbox_daemon(poll_interval=0.01, heartbeat_path=str(hb))
    assert is_heartbeat_fresh(hb, max_age_seconds=10)

    # 2. Неуспешен цикъл -> старият heartbeat НЕ се обновява
    hb.write_text(f"{old_ts:.6f}", encoding="utf-8")
    proc_fail = DummyProcessor([{"processed": 1, "failed": 1}])
    with (
        patch.object(process_outbox, "OutboxProcessor", return_value=proc_fail),
        patch.object(process_outbox.time, "sleep", side_effect=_stop_after_one),
    ):
        process_outbox.run_outbox_daemon(poll_interval=0.01, heartbeat_path=str(hb))
    assert not is_heartbeat_fresh(hb, max_age_seconds=10)

    # 3. Изключение -> старият heartbeat НЕ се обновява
    hb.write_text(f"{old_ts:.6f}", encoding="utf-8")
    proc_exc = DummyProcessor([RuntimeError("boom")])
    with (
        patch.object(process_outbox, "OutboxProcessor", return_value=proc_exc),
        patch.object(process_outbox.time, "sleep", side_effect=_stop_after_one),
    ):
        process_outbox.run_outbox_daemon(poll_interval=0.01, heartbeat_path=str(hb))
    assert not is_heartbeat_fresh(hb, max_age_seconds=10)
