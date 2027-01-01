"""Prometheus-метрики и тихий внутренний HTTP-сервер для воркера Notifications."""

from __future__ import annotations

import logging
import os
import threading
import time
from http.server import ThreadingHTTPServer

from prometheus_client import Counter, Gauge, MetricsHandler

logger = logging.getLogger(__name__)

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
NOTIFICATION_CHANNELS: tuple[str, ...] = ("email", "sms")
NOTIFICATION_NON_RETRYABLE_REASONS: tuple[str, ...] = (
    "auth_error",
    "tls_error",
    "permanent_smtp_error",
    "invalid_recipient",
    "config_error",
    "invalid_input",
    "permanent_error",
)
NOTIFICATION_EXHAUSTED_REASON = "max_attempts_exhausted"
NOTIFICATION_FAILURE_REASONS: tuple[str, ...] = (
    *NOTIFICATION_NON_RETRYABLE_REASONS,
    NOTIFICATION_EXHAUSTED_REASON,
)
NOTIFICATION_AUTH_PROVIDERS: tuple[tuple[str, str], ...] = (
    ("email", "smtp"),
    ("sms", "twilio"),
)

NOTIFICATION_DELIVERIES_FAILED_TOTAL = Counter(
    "notification_deliveries_failed_total",
    "Total permanently failed notification deliveries",
    ["channel", "reason"],
)
NOTIFICATION_PROVIDER_AUTH_ERRORS_TOTAL = Counter(
    "notification_provider_auth_errors_total",
    "Total provider authentication errors (SMTP/Twilio)",
    ["channel", "provider"],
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


def init_delivery_failure_metrics() -> None:
    """Инициализира нулём все комбинации label счётчиков ошибок доставки и авторизации.

    Это необходимо, чтобы increase(...[15m]) фиксировал самую первую ошибку (переход 0 -> 1),
    а не пропускал её из-за отсутствия серии до первого инкремента.
    """
    try:
        for channel in NOTIFICATION_CHANNELS:
            for reason in NOTIFICATION_FAILURE_REASONS:
                NOTIFICATION_DELIVERIES_FAILED_TOTAL.labels(
                    channel=channel,
                    reason=reason,
                )
        for channel, provider in NOTIFICATION_AUTH_PROVIDERS:
            NOTIFICATION_PROVIDER_AUTH_ERRORS_TOTAL.labels(
                channel=channel,
                provider=provider,
            )
    except Exception as exc:  # noqa: BLE001
        logger.debug("Failed to initialize delivery failure metrics: %s", exc)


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
        if worker == "delivery-worker":
            init_delivery_failure_metrics()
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


def record_delivery_permanent_failure(channel: str, reason: str) -> None:
    """Фиксирует окончательно неотправленное уведомление (email или sms)."""
    try:
        NOTIFICATION_DELIVERIES_FAILED_TOTAL.labels(
            channel=channel,
            reason=reason,
        ).inc()
    except Exception as exc:  # noqa: BLE001
        logger.debug("Failed to record permanent delivery failure metric: %s", exc)


def record_provider_auth_error(channel: str, provider: str) -> None:
    """Фиксирует ошибку авторизации провайдера (SMTP/Twilio)."""
    try:
        NOTIFICATION_PROVIDER_AUTH_ERRORS_TOTAL.labels(
            channel=channel,
            provider=provider,
        ).inc()
    except Exception as exc:  # noqa: BLE001
        logger.debug("Failed to record provider auth error metric: %s", exc)
