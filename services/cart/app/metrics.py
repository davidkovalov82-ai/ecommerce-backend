"""Prometheus-метрики HTTP API с низкой кардинальностью labels."""

from __future__ import annotations

import logging
import time
from typing import Any

from fastapi import FastAPI, Response
from prometheus_client import (
    CONTENT_TYPE_LATEST,
    Counter,
    Histogram,
    generate_latest,
)

logger = logging.getLogger(__name__)

EXCLUDED_METRICS_PATHS = frozenset(
    {"/health", "/health/live", "/health/ready", "/metrics"}
)
ALLOWED_HTTP_METHODS = frozenset(
    {"GET", "POST", "PUT", "PATCH", "DELETE", "HEAD", "OPTIONS"}
)
UNMATCHED_ROUTE = "unmatched"

HTTP_REQUESTS_TOTAL = Counter(
    "http_requests_total",
    "Total HTTP requests",
    ["service", "method", "route", "status_code"],
)
HTTP_REQUEST_ERRORS_TOTAL = Counter(
    "http_request_errors_total",
    "Total HTTP error responses (4xx and 5xx)",
    ["service", "method", "route", "status_class"],
)
HTTP_REQUEST_DURATION_SECONDS = Histogram(
    "http_request_duration_seconds",
    "HTTP request duration in seconds",
    ["service", "method", "route"],
    buckets=(0.005, 0.01, 0.025, 0.05, 0.1, 0.25, 0.5, 1.0, 2.5, 5.0, 10.0),
)


def _normalize_method(method: str) -> str:
    upper = method.upper()
    if upper in ALLOWED_HTTP_METHODS:
        return upper
    return "OTHER"


def _resolve_route_label(scope: dict[str, Any]) -> str:
    """Возвращает шаблон маршрута FastAPI (например, /orders/{order_id}) или unmatched."""
    route_obj = scope.get("route")
    route_path = getattr(route_obj, "path", None)
    if isinstance(route_path, str) and route_path:
        return route_path
    return UNMATCHED_ROUTE


class PrometheusMetricsMiddleware:
    """ASGI middleware: считает запросы, ошибки и гистограмму длительности без ID в labels."""

    def __init__(self, app: Any, service_name: str) -> None:
        self.app = app
        self.service_name = service_name

    async def __call__(
        self,
        scope: dict[str, Any],
        receive: Any,
        send: Any,
    ) -> None:
        if scope.get("type") != "http":
            await self.app(scope, receive, send)
            return

        path = str(scope.get("path", "")).split("?", 1)[0]
        if path in EXCLUDED_METRICS_PATHS:
            await self.app(scope, receive, send)
            return

        start = time.perf_counter()
        status_code = 500
        method = _normalize_method(str(scope.get("method", "")))

        async def send_wrapper(message: dict[str, Any]) -> None:
            nonlocal status_code
            if message.get("type") == "http.response.start":
                status_code = int(message.get("status", 500))
            await send(message)

        try:
            await self.app(scope, receive, send_wrapper)
        finally:
            try:
                duration = max(0.0, time.perf_counter() - start)
                route = _resolve_route_label(scope)
                HTTP_REQUESTS_TOTAL.labels(
                    service=self.service_name,
                    method=method,
                    route=route,
                    status_code=str(status_code),
                ).inc()
                HTTP_REQUEST_DURATION_SECONDS.labels(
                    service=self.service_name,
                    method=method,
                    route=route,
                ).observe(duration)
                if status_code >= 400:
                    status_class = "5xx" if status_code >= 500 else "4xx"
                    HTTP_REQUEST_ERRORS_TOTAL.labels(
                        service=self.service_name,
                        method=method,
                        route=route,
                        status_class=status_class,
                    ).inc()
            except Exception as exc:  # noqa: BLE001
                logger.debug("Failed to record HTTP metrics: %s", exc)


def register_metrics(app: FastAPI, service_name: str) -> None:
    """Подключает middleware сбора HTTP-метрик и внутренний эндпоинт /metrics."""
    app.add_middleware(PrometheusMetricsMiddleware, service_name=service_name)

    @app.get("/metrics", include_in_schema=False)
    def metrics_endpoint() -> Response:
        return Response(content=generate_latest(), media_type=CONTENT_TYPE_LATEST)
