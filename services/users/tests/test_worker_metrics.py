"""Unit-тесты метрик воркеров и outbox для сервиса Users."""

from __future__ import annotations

import socket
import urllib.request
from contextlib import nullcontext
from unittest.mock import MagicMock, patch

from prometheus_client.parser import text_string_to_metric_families

from app import metrics


def _metric_value(text: str, name: str, **expected_labels: str) -> float:
    total = 0.0
    for family in text_string_to_metric_families(text):
        for sample in family.samples:
            if sample.name != name:
                continue
            if all(sample.labels.get(k) == v for k, v in expected_labels.items()):
                total += float(sample.value)
    return total


def _free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


def test_resolve_worker_metrics_port(monkeypatch: object) -> None:
    monkeypatch.delenv("METRICS_PORT", raising=False)  # type: ignore[attr-defined]
    assert metrics.resolve_worker_metrics_port(9104) == 9104
    monkeypatch.setenv("METRICS_PORT", "0")  # type: ignore[attr-defined]
    assert metrics.resolve_worker_metrics_port(9104) == 0
    monkeypatch.setenv("METRICS_PORT", "9204")  # type: ignore[attr-defined]
    assert metrics.resolve_worker_metrics_port(9104) == 9204


def test_quiet_worker_metrics_server_serves_and_is_silent(capsys: object) -> None:
    port = _free_port()
    metrics.record_worker_cycle("users-wm-test", "outbox", success=True)
    metrics.record_worker_event("users-wm-test", "outbox", "user.blocked", "success")
    metrics.set_outbox_metrics("users-wm-test", 5, 22.0)

    server = metrics.start_worker_metrics_server(port, host="127.0.0.1")
    assert server is not None
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/metrics", timeout=3) as r:
            assert r.status == 200
            body = r.read().decode("utf-8")
    finally:
        metrics.stop_worker_metrics_server(server)

    captured = capsys.readouterr()  # type: ignore[attr-defined]
    assert captured.err == ""
    assert (
        _metric_value(
            body,
            "worker_cycles_total",
            service="users-wm-test",
            worker="outbox",
            status="success",
        )
        >= 1.0
    )
    assert _metric_value(body, "outbox_pending_events", service="users-wm-test") == 5.0
    assert (
        _metric_value(
            body, "outbox_oldest_pending_age_seconds", service="users-wm-test"
        )
        == 22.0
    )


def test_metrics_server_bind_failure_does_not_raise() -> None:
    assert metrics.start_worker_metrics_server(0) is None
    with patch.object(
        metrics, "ThreadingHTTPServer", side_effect=OSError("port in use")
    ):
        assert metrics.start_worker_metrics_server(9999, host="127.0.0.1") is None


def test_refresh_outbox_metrics_resilience() -> None:
    metrics.refresh_outbox_metrics(
        lambda: nullcontext(MagicMock()),  # type: ignore[arg-type,return-value]
        "users-ts-test",
        lambda _s: (_ for _ in ()).throw(RuntimeError("db down")),
    )
    metrics.refresh_outbox_metrics(
        lambda: nullcontext(MagicMock()),  # type: ignore[arg-type,return-value]
        "users-ts-test",
        lambda _s: (0, 0.0),
    )
    assert (
        metrics.OUTBOX_PENDING_EVENTS.labels(service="users-ts-test")._value.get()
        == 0.0
    )
