"""Prometheus-метрики HTTP API с низкой кардинальностью labels."""

from __future__ import annotations

import logging
import os
import threading
import time
from collections.abc import Callable
from http.server import ThreadingHTTPServer
from typing import Any

from fastapi import FastAPI, Response
from prometheus_client import (
    CONTENT_TYPE_LATEST,
    Counter,
    Gauge,
    Histogram,
    MetricsHandler,
    generate_latest,
)
from sqlalchemy.orm import Session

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
    init_refund_metrics()
    app.add_middleware(PrometheusMetricsMiddleware, service_name=service_name)

    @app.get("/metrics", include_in_schema=False)
    def metrics_endpoint() -> Response:
        return Response(content=generate_latest(), media_type=CONTENT_TYPE_LATEST)


PAYMENT_REFUND_FAILURE_REASONS: tuple[str, ...] = (
    "stripe_transient_error",
    "stripe_permanent_error",
    "timeout",
    "stripe_refund_failed",
    "config_error",
    "amount_mismatch",
    "refund_failed_after_succeeded",
)
PAYMENT_REFUND_OUTCOMES: tuple[str, ...] = ("succeeded", "failed")

PAYMENT_REFUND_FAILURES_TOTAL = Counter(
    "payment_refund_failures_total",
    "Total payment refund failures in Payments service",
    ["reason"],
)
PAYMENT_REFUNDS_TOTAL = Counter(
    "payment_refunds_total",
    "Total finalized payment refunds",
    ["status"],
)
PAYMENT_REFUNDS_INCOMPLETE = Gauge(
    "payment_refunds_incomplete",
    "Number of incomplete payment refunds",
    ["service"],
)
PAYMENT_REFUND_OLDEST_INCOMPLETE_AGE_SECONDS = Gauge(
    "payment_refund_oldest_incomplete_age_seconds",
    "Age in seconds of the oldest incomplete payment refund",
    ["service"],
)
PAYMENT_REFUNDS_UNRESOLVED_FAILED = Gauge(
    "payment_refunds_unresolved_failed",
    "Number of unresolved failed payment refunds (failed or refund_failed_after_succeeded without subsequent success)",
    ["service"],
)


def init_refund_metrics() -> None:
    """Инициализирует нулём все комбинации label метрик возвратов, чтобы алерт видел первую ошибку."""
    try:
        for reason in PAYMENT_REFUND_FAILURE_REASONS:
            PAYMENT_REFUND_FAILURES_TOTAL.labels(reason=reason)
        for status in PAYMENT_REFUND_OUTCOMES:
            PAYMENT_REFUNDS_TOTAL.labels(status=status)
        PAYMENT_REFUNDS_INCOMPLETE.labels(service="payments").set(0.0)
        PAYMENT_REFUND_OLDEST_INCOMPLETE_AGE_SECONDS.labels(service="payments").set(0.0)
        PAYMENT_REFUNDS_UNRESOLVED_FAILED.labels(service="payments").set(0.0)
    except Exception as exc:  # noqa: BLE001
        logger.debug("Failed to initialize refund metrics: %s", exc)


def set_refund_backlog_metrics(
    service: str,
    incomplete_count: int,
    oldest_age_seconds: float,
    unresolved_failed_count: int = 0,
) -> None:
    """Обновляет gauges незавершённых и неразрешённых неудачных возвратов."""
    try:
        PAYMENT_REFUNDS_INCOMPLETE.labels(service=service).set(max(0, incomplete_count))
        PAYMENT_REFUND_OLDEST_INCOMPLETE_AGE_SECONDS.labels(service=service).set(
            max(0.0, oldest_age_seconds)
        )
        PAYMENT_REFUNDS_UNRESOLVED_FAILED.labels(service=service).set(
            max(0, unresolved_failed_count)
        )
    except Exception as exc:  # noqa: BLE001
        logger.debug("Failed to set refund backlog metrics: %s", exc)


def refresh_refund_backlog_metrics(
    session_factory: Callable[[], Session],
    service: str,
    stats_query: Callable[[Session], tuple[int, float, int]],
) -> None:
    """Читает состояние возвратов из БД и обновляет gauges."""
    try:
        with session_factory() as session:
            incomplete_count, oldest_age_seconds, unresolved_failed_count = stats_query(
                session
            )
        set_refund_backlog_metrics(
            service,
            incomplete_count,
            oldest_age_seconds,
            unresolved_failed_count,
        )
    except Exception as exc:  # noqa: BLE001
        logger.warning(
            "Failed to refresh refund backlog metrics for %s: %s", service, exc
        )


def record_refund_failure(reason: str) -> None:
    """Фиксирует ошибку или сбой при выполнении возврата Stripe."""
    try:
        normalized = (
            reason
            if reason in PAYMENT_REFUND_FAILURE_REASONS
            else "stripe_transient_error"
        )
        PAYMENT_REFUND_FAILURES_TOTAL.labels(reason=normalized).inc()
    except Exception as exc:  # noqa: BLE001
        logger.debug("Failed to record refund failure metric: %s", exc)


def record_refund_outcome(status: str) -> None:
    """Фиксирует терминальный результат возврата (succeeded или failed)."""
    try:
        normalized = status if status in PAYMENT_REFUND_OUTCOMES else "failed"
        PAYMENT_REFUNDS_TOTAL.labels(status=normalized).inc()
    except Exception as exc:  # noqa: BLE001
        logger.debug("Failed to record refund outcome metric: %s", exc)


WORKER_CYCLES_TOTAL = Counter(
    "worker_cycles_total",
    "Total worker loop cycles",
    ["service", "worker", "status"],
)
WORKER_EVENTS_PROCESSED_TOTAL = Counter(
    "worker_events_processed_total",
    "Total events processed by worker",
    ["service", "worker", "event_type", "result"],
)
WORKER_START_TIMESTAMP_SECONDS = Gauge(
    "worker_start_timestamp_seconds",
    "Unix timestamp when worker started",
    ["service", "worker"],
)
WORKER_LAST_SUCCESS_TIMESTAMP_SECONDS = Gauge(
    "worker_last_success_timestamp_seconds",
    "Unix timestamp of last successful worker cycle",
    ["service", "worker"],
)
OUTBOX_PENDING_EVENTS = Gauge(
    "outbox_pending_events",
    "Number of pending events waiting in outbox table",
    ["service"],
)
OUTBOX_OLDEST_PENDING_AGE_SECONDS = Gauge(
    "outbox_oldest_pending_age_seconds",
    "Age in seconds of the oldest pending outbox event",
    ["service"],
)


class _QuietMetricsHandler(MetricsHandler):
    """HTTP-обработчик Prometheus без текстовых access-логов в stderr."""

    def log_message(self, format: str, *args: object) -> None:
        return


def resolve_worker_metrics_port(default_port: int) -> int:
    """Читает METRICS_PORT из окружения (0 отключает сервер метрик)."""
    raw = os.environ.get("METRICS_PORT")
    if raw is None or not raw.strip():
        return default_port
    try:
        port = int(raw.strip())
    except ValueError:
        logger.warning(
            "Invalid METRICS_PORT=%r; falling back to default %s",
            raw,
            default_port,
        )
        return default_port
    if port < 0 or port > 65535:
        logger.warning(
            "Out-of-range METRICS_PORT=%s; falling back to default %s",
            port,
            default_port,
        )
        return default_port
    return port


def start_worker_metrics_server(
    port: int | None,
    host: str = "0.0.0.0",
) -> ThreadingHTTPServer | None:
    """Запускает внутренний HTTP-сервер метрик в daemon-потоке; сбой не останавливает воркер."""
    if port is None or port <= 0:
        return None
    try:
        server = ThreadingHTTPServer((host, port), _QuietMetricsHandler)
        thread = threading.Thread(
            target=server.serve_forever,
            name="worker-metrics-server",
            daemon=True,
        )
        thread.start()
        logger.info("Started worker metrics server on %s:%s", host, port)
        return server
    except Exception as exc:  # noqa: BLE001
        logger.warning(
            "Failed to start worker metrics server on %s:%s: %s",
            host,
            port,
            exc,
        )
        return None


def stop_worker_metrics_server(server: ThreadingHTTPServer | None) -> None:
    """Аккуратно останавливает HTTP-сервер метрик воркера."""
    if server is None:
        return
    try:
        server.shutdown()
        server.server_close()
    except Exception as exc:  # noqa: BLE001
        logger.debug("Failed to stop worker metrics server cleanly: %s", exc)


def init_worker_metrics(service: str, worker: str) -> None:
    """Инициализирует стартовые метрики воркера, чтобы WorkerStuck видел зависание до первого цикла."""
    try:
        WORKER_START_TIMESTAMP_SECONDS.labels(service=service, worker=worker).set(
            time.time()
        )
        WORKER_LAST_SUCCESS_TIMESTAMP_SECONDS.labels(
            service=service, worker=worker
        ).set(0.0)
        WORKER_CYCLES_TOTAL.labels(service=service, worker=worker, status="success")
        WORKER_CYCLES_TOTAL.labels(service=service, worker=worker, status="error")
        init_refund_metrics()
    except Exception as exc:  # noqa: BLE001
        logger.debug("Failed to initialize worker metrics: %s", exc)


def record_worker_cycle(service: str, worker: str, *, success: bool) -> None:
    """Фиксирует завершённый цикл воркера и время последнего успешного цикла."""
    try:
        status = "success" if success else "error"
        WORKER_CYCLES_TOTAL.labels(service=service, worker=worker, status=status).inc()
        if success:
            WORKER_LAST_SUCCESS_TIMESTAMP_SECONDS.labels(
                service=service,
                worker=worker,
            ).set(time.time())
    except Exception as exc:  # noqa: BLE001
        logger.debug("Failed to record worker cycle metric: %s", exc)


def record_worker_event(
    service: str,
    worker: str,
    event_type: str,
    result: str,
) -> None:
    """Фиксирует обработанное событие воркером."""
    try:
        WORKER_EVENTS_PROCESSED_TOTAL.labels(
            service=service,
            worker=worker,
            event_type=event_type,
            result=result,
        ).inc()
    except Exception as exc:  # noqa: BLE001
        logger.debug("Failed to record worker event metric: %s", exc)


def set_outbox_metrics(
    service: str,
    pending_count: int,
    oldest_age_seconds: float,
) -> None:
    """Обновляет gauges числа ожидающих outbox-событий и возраста старейшего."""
    try:
        OUTBOX_PENDING_EVENTS.labels(service=service).set(max(0, pending_count))
        OUTBOX_OLDEST_PENDING_AGE_SECONDS.labels(service=service).set(
            max(0.0, oldest_age_seconds)
        )
    except Exception as exc:  # noqa: BLE001
        logger.debug("Failed to set outbox metrics: %s", exc)


def refresh_outbox_metrics(
    session_factory: Callable[[], Session],
    service: str,
    stats_query: Callable[[Session], tuple[int, float]],
) -> None:
    """Читает состояние outbox из БД и обновляет gauges; ошибки не останавливают воркер."""
    try:
        with session_factory() as session:
            pending_count, oldest_age_seconds = stats_query(session)
        set_outbox_metrics(service, pending_count, oldest_age_seconds)
    except Exception as exc:  # noqa: BLE001
        logger.warning("Failed to refresh outbox metrics for %s: %s", service, exc)
