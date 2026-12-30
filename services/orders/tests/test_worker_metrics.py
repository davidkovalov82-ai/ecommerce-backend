"""Unit-тесты метрик воркеров и outbox для сервиса Orders."""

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
    assert metrics.resolve_worker_metrics_port(9101) == 9101
    monkeypatch.setenv("METRICS_PORT", "0")  # type: ignore[attr-defined]
    assert metrics.resolve_worker_metrics_port(9101) == 0
    monkeypatch.setenv("METRICS_PORT", "9201")  # type: ignore[attr-defined]
    assert metrics.resolve_worker_metrics_port(9101) == 9201
    monkeypatch.setenv("METRICS_PORT", "invalid")  # type: ignore[attr-defined]
    assert metrics.resolve_worker_metrics_port(9101) == 9101
    monkeypatch.setenv("METRICS_PORT", "70000")  # type: ignore[attr-defined]
    assert metrics.resolve_worker_metrics_port(9101) == 9101


def test_quiet_worker_metrics_server_serves_and_is_silent(capsys: object) -> None:
    port = _free_port()
    metrics.record_worker_cycle("orders-wm-test", "outbox", success=True)
    metrics.record_worker_event("orders-wm-test", "outbox", "order.paid", "success")
    metrics.set_outbox_metrics("orders-wm-test", 3, 12.5)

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
            service="orders-wm-test",
            worker="outbox",
            status="success",
        )
        >= 1.0
    )
    assert (
        _metric_value(
            body,
            "worker_events_processed_total",
            service="orders-wm-test",
            worker="outbox",
            event_type="order.paid",
            result="success",
        )
        >= 1.0
    )
    assert _metric_value(body, "outbox_pending_events", service="orders-wm-test") == 3.0
    assert (
        _metric_value(
            body, "outbox_oldest_pending_age_seconds", service="orders-wm-test"
        )
        == 12.5
    )


def test_metrics_server_bind_failure_does_not_raise() -> None:
    assert metrics.start_worker_metrics_server(0) is None
    with patch.object(
        metrics, "ThreadingHTTPServer", side_effect=OSError("port in use")
    ):
        assert metrics.start_worker_metrics_server(9999, host="127.0.0.1") is None


def test_worker_cycle_timestamp_and_refresh_resilience() -> None:
    metrics.record_worker_cycle("orders-ts-test", "outbox", success=True)
    ts_after_ok = metrics.WORKER_LAST_SUCCESS_TIMESTAMP_SECONDS.labels(
        service="orders-ts-test", worker="outbox"
    )._value.get()
    assert ts_after_ok > 0

    metrics.record_worker_cycle("orders-ts-test", "outbox", success=False)
    ts_after_err = metrics.WORKER_LAST_SUCCESS_TIMESTAMP_SECONDS.labels(
        service="orders-ts-test", worker="outbox"
    )._value.get()
    assert ts_after_err == ts_after_ok

    def _boom_query(_session: object) -> tuple[int, float]:
        raise RuntimeError("db down")

    metrics.refresh_outbox_metrics(
        lambda: nullcontext(MagicMock()),  # type: ignore[arg-type,return-value]
        "orders-ts-test",
        _boom_query,
    )

    with patch.object(
        metrics.WORKER_EVENTS_PROCESSED_TOTAL,
        "labels",
        side_effect=RuntimeError("registry error"),
    ):
        metrics.record_worker_event("orders-ts-test", "outbox", "order.paid", "success")

    metrics.refresh_outbox_metrics(
        lambda: nullcontext(MagicMock()),  # type: ignore[arg-type,return-value]
        "orders-ts-test",
        lambda _s: (4, 45.0),
    )
    assert (
        metrics.OUTBOX_PENDING_EVENTS.labels(service="orders-ts-test")._value.get()
        == 4.0
    )
    assert (
        metrics.OUTBOX_OLDEST_PENDING_AGE_SECONDS.labels(
            service="orders-ts-test"
        )._value.get()
        == 45.0
    )


def test_init_worker_metrics_sets_cold_start_gauges() -> None:
    metrics.init_worker_metrics("orders-cold-test", "outbox")
    assert (
        metrics.WORKER_START_TIMESTAMP_SECONDS.labels(
            service="orders-cold-test", worker="outbox"
        )._value.get()
        > 0
    )
    assert (
        metrics.WORKER_LAST_SUCCESS_TIMESTAMP_SECONDS.labels(
            service="orders-cold-test", worker="outbox"
        )._value.get()
        == 0.0
    )
