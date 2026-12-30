"""Тесты Prometheus-метрик HTTP API для сервиса Payments."""

import logging

from fastapi import FastAPI
from fastapi.testclient import TestClient
from prometheus_client.parser import text_string_to_metric_families

from app.logging_config import configure_logging
from app.main import app
from app.metrics import register_metrics

_FORBIDDEN_LABELS = {"user_id", "order_id", "request_id", "email"}


def _metric_value(text: str, name: str, **expected_labels: str) -> float:
    total = 0.0
    for family in text_string_to_metric_families(text):
        for sample in family.samples:
            if sample.name != name:
                continue
            if all(sample.labels.get(k) == v for k, v in expected_labels.items()):
                total += float(sample.value)
    return total


def _all_label_names(text: str) -> set[str]:
    names: set[str] = set()
    for family in text_string_to_metric_families(text):
        for sample in family.samples:
            names.update(sample.labels.keys())
    return names


def test_metrics_endpoint_and_openapi_hidden() -> None:
    client = TestClient(app)
    resp = client.get("/metrics")
    assert resp.status_code == 200
    assert "text/plain" in resp.headers.get("content-type", "")
    assert "http_requests_total" in resp.text

    openapi_paths = client.get("/openapi.json").json().get("paths", {})
    assert "/metrics" not in openapi_paths


def test_route_templates_unmatched_and_no_forbidden_labels() -> None:
    client = TestClient(app)
    before = client.get("/metrics").text

    assert client.post("/internal/payments/orders/10101/cancel").status_code in (
        401,
        403,
        422,
    )
    assert client.post("/internal/payments/orders/20202/cancel").status_code in (
        401,
        403,
        422,
    )
    assert client.get("/does-not-exist/abc-111").status_code == 404
    assert client.get("/does-not-exist/def-222").status_code == 404

    after = client.get("/metrics").text
    assert (
        _metric_value(
            after,
            "http_requests_total",
            service="payments",
            method="POST",
            route="/internal/payments/orders/{order_id}/cancel",
        )
        - _metric_value(
            before,
            "http_requests_total",
            service="payments",
            method="POST",
            route="/internal/payments/orders/{order_id}/cancel",
        )
        == 2.0
    )
    assert (
        _metric_value(
            after,
            "http_request_duration_seconds_count",
            service="payments",
            method="POST",
            route="/internal/payments/orders/{order_id}/cancel",
        )
        - _metric_value(
            before,
            "http_request_duration_seconds_count",
            service="payments",
            method="POST",
            route="/internal/payments/orders/{order_id}/cancel",
        )
        == 2.0
    )
    assert (
        _metric_value(
            after,
            "http_request_errors_total",
            service="payments",
            method="POST",
            route="/internal/payments/orders/{order_id}/cancel",
            status_class="4xx",
        )
        - _metric_value(
            before,
            "http_request_errors_total",
            service="payments",
            method="POST",
            route="/internal/payments/orders/{order_id}/cancel",
            status_class="4xx",
        )
        == 2.0
    )
    assert (
        _metric_value(
            after,
            "http_requests_total",
            service="payments",
            method="GET",
            route="unmatched",
            status_code="404",
        )
        - _metric_value(
            before,
            "http_requests_total",
            service="payments",
            method="GET",
            route="unmatched",
            status_code="404",
        )
        == 2.0
    )

    for raw_id in ("10101", "20202", "abc-111", "def-222"):
        assert f'route="/internal/payments/orders/{raw_id}' not in after
        assert f'route="/does-not-exist/{raw_id}' not in after
    assert not (_all_label_names(after) & _FORBIDDEN_LABELS)


def test_health_and_metrics_excluded_from_metrics_and_access_log(
    caplog: object,
) -> None:
    configure_logging("payments", "api", level="INFO")
    client = TestClient(app)
    before = client.get("/metrics").text
    with caplog.at_level(logging.INFO):  # type: ignore[attr-defined]
        assert client.get("/health/live").status_code == 200
        assert client.get("/metrics").status_code == 200
        http_logs = [
            r
            for r in caplog.records  # type: ignore[attr-defined]
            if r.name == "payments.http"
        ]
    after = client.get("/metrics").text

    assert http_logs == []
    assert (
        _metric_value(
            after, "http_requests_total", service="payments", route="/metrics"
        )
        == 0.0
    )
    assert (
        _metric_value(
            after, "http_requests_total", service="payments", route="/health/live"
        )
        == 0.0
    )
    assert _metric_value(after, "http_requests_total", service="payments") == (
        _metric_value(before, "http_requests_total", service="payments")
    )


def test_5xx_increments_error_counter() -> None:
    test_app = FastAPI()
    register_metrics(test_app, "payments-err-test")

    @test_app.get("/boom/{item_id}")
    def boom(item_id: int) -> dict[str, int]:
        raise RuntimeError(f"boom {item_id}")

    client = TestClient(test_app, raise_server_exceptions=False)
    before = client.get("/metrics").text
    resp = client.get("/boom/42")
    assert resp.status_code == 500
    after = client.get("/metrics").text

    assert (
        _metric_value(
            after,
            "http_request_errors_total",
            service="payments-err-test",
            method="GET",
            route="/boom/{item_id}",
            status_class="5xx",
        )
        - _metric_value(
            before,
            "http_request_errors_total",
            service="payments-err-test",
            method="GET",
            route="/boom/{item_id}",
            status_class="5xx",
        )
        == 1.0
    )
