"""Тестове за /health, /health/live, /health/ready и heartbeat на Catalog."""

import time
from pathlib import Path
from unittest.mock import MagicMock

from fastapi.testclient import TestClient
from sqlalchemy.exc import OperationalError

from app.dependencies import get_db_session
from app.heartbeat import is_heartbeat_fresh, write_heartbeat
from app.main import app


def test_health_endpoints_ok(client: TestClient) -> None:
    assert client.get("/health").status_code == 200
    assert client.get("/health/live").json() == {"status": "ok"}
    ready = client.get("/health/ready")
    assert ready.status_code == 200
    assert ready.json() == {"status": "ok", "database": "ok"}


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
