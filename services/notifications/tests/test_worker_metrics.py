"""Unit-тесты метрик воркера Notifications."""

from __future__ import annotations

import socket
import urllib.request
from unittest.mock import patch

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
    assert metrics.resolve_worker_metrics_port(9106) == 9106
    monkeypatch.setenv("METRICS_PORT", "0")  # type: ignore[attr-defined]
    assert metrics.resolve_worker_metrics_port(9106) == 0


def test_quiet_worker_metrics_server_serves_and_is_silent(capsys: object) -> None:
    port = _free_port()
    metrics.record_worker_cycle("notifications-wm-test", "consumer", success=True)
    metrics.record_worker_event(
        "notifications-wm-test", "delivery-worker", "order.paid", "sent"
    )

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
            service="notifications-wm-test",
            worker="consumer",
            status="success",
        )
        >= 1.0
    )
    assert (
        _metric_value(
            body,
            "worker_events_processed_total",
            service="notifications-wm-test",
            worker="delivery-worker",
            event_type="order.paid",
            result="sent",
        )
        >= 1.0
    )


def test_metrics_server_bind_failure_does_not_raise() -> None:
    assert metrics.start_worker_metrics_server(0) is None
    with patch.object(
        metrics, "ThreadingHTTPServer", side_effect=OSError("port in use")
    ):
        assert metrics.start_worker_metrics_server(9999, host="127.0.0.1") is None


def test_init_worker_metrics_sets_cold_start_gauges() -> None:
    metrics.init_worker_metrics("notifications-cold-test", "consumer")
    assert (
        metrics.WORKER_START_TIMESTAMP_SECONDS.labels(
            service="notifications-cold-test", worker="consumer"
        )._value.get()
        > 0
    )
    assert (
        metrics.WORKER_LAST_SUCCESS_TIMESTAMP_SECONDS.labels(
            service="notifications-cold-test", worker="consumer"
        )._value.get()
        == 0.0
    )


def test_init_delivery_worker_preinitializes_all_failure_label_combinations() -> None:
    """Все комбинации (channel, reason) должны быть инициализированы нулём до первой ошибки."""
    from prometheus_client import generate_latest

    metrics.init_worker_metrics("notifications-init-test", "delivery-worker")
    body = generate_latest().decode("utf-8")

    expected_pairs = {
        (ch, reason)
        for ch in metrics.NOTIFICATION_CHANNELS
        for reason in metrics.NOTIFICATION_FAILURE_REASONS
    }
    found_pairs: set[tuple[str, str]] = set()
    for family in text_string_to_metric_families(body):
        for sample in family.samples:
            if sample.name == "notification_deliveries_failed_total":
                found_pairs.add((sample.labels["channel"], sample.labels["reason"]))

    assert expected_pairs.issubset(found_pairs)
    assert metrics.NOTIFICATION_EXHAUSTED_REASON in metrics.NOTIFICATION_FAILURE_REASONS
    for ch, provider in metrics.NOTIFICATION_AUTH_PROVIDERS:
        val = _metric_value(
            body,
            "notification_provider_auth_errors_total",
            channel=ch,
            provider=provider,
        )
        assert val >= 0.0
