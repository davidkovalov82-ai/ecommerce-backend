"""Структурированное JSON-логирование, маскирование ПДн/секретов и сквозной request_id."""

from __future__ import annotations

import datetime
import json
import logging
import os
import re
import sys
import time
import uuid
from collections.abc import Iterator, Mapping
from contextlib import contextmanager
from contextvars import ContextVar, Token
from typing import Any

REQUEST_ID_HEADER = "X-Request-ID"
AMQP_REQUEST_ID_HEADER = "x-request-id"
REQUEST_ID_RE = re.compile(r"^[A-Za-z0-9_-]{8,64}$")
HEALTH_PATHS = frozenset({"/health", "/health/live", "/health/ready"})
METRICS_PATHS = frozenset({"/metrics"})
SILENT_ACCESS_LOG_PATHS = HEALTH_PATHS | METRICS_PATHS

_request_id_var: ContextVar[str | None] = ContextVar("request_id", default=None)
_configured_component: str | None = None

_PEM_KEY_RE = re.compile(
    r"-----BEGIN [A-Z0-9 ]*PRIVATE KEY-----.*?-----END [A-Z0-9 ]*PRIVATE KEY-----",
    re.DOTALL,
)
_BEARER_RE = re.compile(r"(?i)\b(Bearer)\s+[A-Za-z0-9._~+/=-]+")
_JWT_RE = re.compile(r"\beyJ[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}\b")
_REFRESH_TOKEN_RE = re.compile(r"\brt_[A-Za-z0-9_-]{24,}\b")
_STRIPE_KEY_RE = re.compile(
    r"\b(?:sk|pk|rk)_(?:live|test)_[A-Za-z0-9]{6,}\b|\bwhsec_[A-Za-z0-9_]{6,}\b"
)
_STRIPE_SIG_RE = re.compile(r"(?i)(stripe-signature\s*[:=]\s*)[^\s\"';}]+")
_SENSITIVE_FIELD_NAMES = (
    r"current_password|new_password|password|passwd|pwd|"
    r"access_token|refresh_token|reset_token|auth_token|reset_code|"
    r"x-internal-token|internal_auth_token|stripe-signature|"
    r"authorization|set-cookie|cookie|client_secret|api_key|secret|"
    r"card_number|pan|cvv|cvc|token"
)
_JSON_SENSITIVE_RE = re.compile(
    rf'(?i)("(?P<key>{_SENSITIVE_FIELD_NAMES})"\s*:\s*)("(?:\\.|[^"\\])*"|[^,\}}\]]+)'
)
_KV_SENSITIVE_RE = re.compile(
    rf"(?i)(?P<prefix>(?:^|[\s,&;?])(?P<key>{_SENSITIVE_FIELD_NAMES})\s*[=:]\s*)"
    r'(?P<value>"(?:\\.|[^"\\])*"|\'(?:\\.|[^\'\\])*\'|[^\s,&;}\]]+)'
)
_EMAIL_RE = re.compile(
    r"(?<![A-Za-z0-9._%+-])([A-Za-z0-9._%+-])([A-Za-z0-9._%+-]*)@([A-Za-z0-9.-]+\.[A-Za-z]{2,})(?![A-Za-z0-9.-])"
)
_INTL_PHONE_RE = re.compile(r"(?<!\w)(\+\d[\d\s\-()]{5,17}\d)(?!\w)")
_PHONE_KV_RE = re.compile(
    r"(?i)(?P<prefix>(?:^|[\s,&;?\"'])(?:customer_)?phone[\"']?\s*[=:]\s*[\"']?)"
    r"(?P<value>\+?\d[\d\s\-()]{5,17}\d)"
)
_CARD_CANDIDATE_RE = re.compile(r"(?<!\d)(?:\d[ -]?){12,18}\d(?!\d)")


def normalize_request_id(value: Any) -> str | None:
    """Возвращает валидный request_id или None, если формат недопустим."""
    if value is None:
        return None
    if isinstance(value, (bytes, bytearray)):
        try:
            text = value.decode("ascii")
        except UnicodeDecodeError:
            return None
    elif isinstance(value, str):
        text = value
    else:
        return None
    text = text.strip()
    if REQUEST_ID_RE.fullmatch(text):
        return text
    return None


def resolve_or_generate_request_id(value: Any = None) -> str:
    """Принимает валидный X-Request-ID или генерирует новый 32-символьный hex ID."""
    normalized = normalize_request_id(value)
    if normalized is not None:
        return normalized
    return uuid.uuid4().hex


def get_request_id() -> str | None:
    """Возвращает текущий request_id из контекста выполнения."""
    return _request_id_var.get()


def set_request_id(value: str | None) -> Token[str | None]:
    """Устанавливает request_id в контекст и возвращает токен для сброса."""
    return _request_id_var.set(normalize_request_id(value))


def reset_request_id(token: Token[str | None]) -> None:
    """Восстанавливает предыдущий request_id по токену."""
    _request_id_var.reset(token)


def clear_request_id() -> None:
    """Очищает request_id в текущем контексте."""
    _request_id_var.set(None)


@contextmanager
def request_id_context(value: Any) -> Iterator[str | None]:
    """Контекстный менеджер, который всегда восстанавливает/очищает request_id в finally."""
    normalized = normalize_request_id(value)
    token = _request_id_var.set(normalized)
    try:
        yield normalized
    finally:
        _request_id_var.reset(token)


def extract_request_id_from_headers(headers: Mapping[Any, Any] | None) -> str | None:
    """Извлекает валидный x-request-id из HTTP или AMQP заголовков без учёта регистра."""
    if not headers or not isinstance(headers, Mapping):
        return None
    for raw_key, raw_val in headers.items():
        if isinstance(raw_key, (bytes, bytearray)):
            try:
                key = raw_key.decode("ascii").lower()
            except UnicodeDecodeError:
                continue
        else:
            key = str(raw_key).lower()
        if key == AMQP_REQUEST_ID_HEADER:
            return normalize_request_id(raw_val)
    return None


def build_request_id_headers() -> dict[str, str]:
    """Возвращает заголовок X-Request-ID для исходящих внутренних HTTP-вызовов."""
    rid = get_request_id()
    if rid:
        return {REQUEST_ID_HEADER: rid}
    return {}


def build_amqp_headers(request_id: str | None = None) -> dict[str, str] | None:
    """Возвращает AMQP headers с x-request-id (или None, если ID отсутствует)."""
    rid = normalize_request_id(
        request_id if request_id is not None else get_request_id()
    )
    if rid:
        return {AMQP_REQUEST_ID_HEADER: rid}
    return None


def _luhn_valid(digits: str) -> bool:
    if not (13 <= len(digits) <= 19) or not digits.isdigit():
        return False
    total = 0
    reverse_digits = digits[::-1]
    for idx, ch in enumerate(reverse_digits):
        n = int(ch)
        if idx % 2 == 1:
            n *= 2
            if n > 9:
                n -= 9
        total += n
    return total % 10 == 0


def _mask_card_match(match: re.Match[str]) -> str:
    raw = match.group(0)
    digits = re.sub(r"\D", "", raw)
    if _luhn_valid(digits):
        return f"[REDACTED_CARD_****{digits[-4:]}]"
    return raw


def _mask_email_match(match: re.Match[str]) -> str:
    first_char, _rest, domain = match.groups()
    return f"{first_char}***@{domain}"


def _mask_phone_value(raw: str) -> str:
    has_plus = raw.lstrip().startswith("+")
    digits = re.sub(r"\D", "", raw)
    if len(digits) < 6:
        return "***"
    prefix = f"+{digits[:2]}" if has_plus else digits[:2]
    return f"{prefix}***{digits[-2:]}"


def _mask_phone_kv_match(match: re.Match[str]) -> str:
    return f"{match.group('prefix')}{_mask_phone_value(match.group('value'))}"


def redact_sensitive_text(text: str) -> str:
    """Редактирует секреты, токены, ключи, пароли, карты и маскирует email/телефон."""
    if not text:
        return text
    out = _PEM_KEY_RE.sub("[REDACTED_PRIVATE_KEY]", text)
    out = _BEARER_RE.sub(r"\1 [REDACTED]", out)
    out = _JWT_RE.sub("[REDACTED_JWT]", out)
    out = _REFRESH_TOKEN_RE.sub("[REDACTED_REFRESH_TOKEN]", out)
    out = _STRIPE_KEY_RE.sub("[REDACTED_STRIPE_KEY]", out)
    out = _STRIPE_SIG_RE.sub(r"\1[REDACTED]", out)
    out = _JSON_SENSITIVE_RE.sub(r'\1"[REDACTED]"', out)
    out = _KV_SENSITIVE_RE.sub(r"\g<prefix>[REDACTED]", out)
    out = _EMAIL_RE.sub(_mask_email_match, out)
    out = _PHONE_KV_RE.sub(_mask_phone_kv_match, out)
    out = _INTL_PHONE_RE.sub(lambda m: _mask_phone_value(m.group(1)), out)
    out = _CARD_CANDIDATE_RE.sub(_mask_card_match, out)
    return out


class JsonLogFormatter(logging.Formatter):
    """Однострочный JSON-форматтер с UTC timestamp, request_id и редактированием данных."""

    def __init__(self, service: str, component: str) -> None:
        super().__init__()
        self.service = service
        self.component = component

    def format(self, record: logging.LogRecord) -> str:
        dt = datetime.datetime.fromtimestamp(record.created, tz=datetime.UTC)
        timestamp = dt.isoformat().replace("+00:00", "Z")
        request_id = normalize_request_id(
            record.__dict__.get("request_id") or get_request_id()
        )
        message = redact_sensitive_text(record.getMessage())

        payload: dict[str, Any] = {
            "timestamp": timestamp,
            "level": record.levelname,
            "service": self.service,
            "component": self.component,
            "logger": record.name,
            "message": message,
            "request_id": request_id,
        }

        for field in ("method", "path", "status", "duration_ms"):
            if field in record.__dict__ and record.__dict__[field] is not None:
                val = record.__dict__[field]
                if field == "path" and isinstance(val, str):
                    val = redact_sensitive_text(val.split("?", 1)[0])
                payload[field] = val

        if record.exc_info:
            tb_text = self.formatException(record.exc_info)
            payload["traceback"] = redact_sensitive_text(tb_text)

        return json.dumps(payload, ensure_ascii=False)


def _resolve_log_level(level: str | None) -> int:
    raw = (level or os.environ.get("LOG_LEVEL") or "INFO").strip().upper()
    resolved = logging.getLevelName(raw)
    if isinstance(resolved, int):
        return resolved
    return logging.INFO


def configure_logging(
    service: str,
    component: str,
    *,
    level: str | None = None,
    only_if_unconfigured: bool = False,
) -> None:
    """Настраивает корневой логгер и сторонние логгеры на однострочный JSON в stdout."""
    global _configured_component
    if only_if_unconfigured and _configured_component is not None:
        return
    effective_level = _resolve_log_level(level)
    root = logging.getLogger()
    root.setLevel(effective_level)

    # Сохраняем capture-обработчики pytest (caplog), чтобы не ломать тесты
    preserved = [h for h in root.handlers if type(h).__module__.startswith("_pytest")]
    handler = logging.StreamHandler(sys.stdout)
    handler.setLevel(effective_level)
    handler.setFormatter(JsonLogFormatter(service=service, component=component))
    root.handlers = [*preserved, handler]
    _configured_component = f"{service}:{component}"

    for logger_name in (
        "uvicorn",
        "uvicorn.error",
        "alembic",
        "alembic.runtime.migration",
    ):
        lgr = logging.getLogger(logger_name)
        lgr.handlers.clear()
        lgr.propagate = True
        lgr.setLevel(effective_level)

    # Отключаем дублирующие text access-логи uvicorn
    uvicorn_access = logging.getLogger("uvicorn.access")
    uvicorn_access.handlers.clear()
    uvicorn_access.propagate = False
    uvicorn_access.disabled = True

    noisy_level = logging.DEBUG if effective_level <= logging.DEBUG else logging.WARNING
    for noisy in ("pika", "httpx", "httpcore", "sqlalchemy.engine"):
        logging.getLogger(noisy).setLevel(noisy_level)


class RequestLoggingMiddleware:
    """ASGI middleware: извлекает/генерирует X-Request-ID и пишет один JSON access log."""

    def __init__(self, app: Any, service_name: str) -> None:
        self.app = app
        self.service_name = service_name
        self._logger = logging.getLogger(f"{service_name}.http")

    async def __call__(
        self,
        scope: dict[str, Any],
        receive: Any,
        send: Any,
    ) -> None:
        if scope.get("type") != "http":
            await self.app(scope, receive, send)
            return

        headers = scope.get("headers") or []
        incoming_id: str | None = None
        for key, value in headers:
            if key.lower() == b"x-request-id":
                incoming_id = normalize_request_id(value)
                break

        request_id = resolve_or_generate_request_id(incoming_id)
        method = scope.get("method", "")
        # Намеренно берём только path без query_string
        path = str(scope.get("path", "")).split("?", 1)[0]
        start = time.perf_counter()
        status_code = 500
        token = _request_id_var.set(request_id)

        async def send_wrapper(message: dict[str, Any]) -> None:
            nonlocal status_code
            if message.get("type") == "http.response.start":
                status_code = int(message.get("status", 500))
                resp_headers = [
                    (k, v)
                    for (k, v) in (message.get("headers") or [])
                    if k.lower() != b"x-request-id"
                ]
                resp_headers.append((b"x-request-id", request_id.encode("ascii")))
                message = {**message, "headers": resp_headers}
            await send(message)

        try:
            await self.app(scope, receive, send_wrapper)
        except Exception:
            duration_ms = round((time.perf_counter() - start) * 1000, 2)
            self._logger.exception(
                "HTTP request failed",
                extra={
                    "request_id": request_id,
                    "method": method,
                    "path": path,
                    "status": 500,
                    "duration_ms": duration_ms,
                },
            )
            raise
        else:
            duration_ms = round((time.perf_counter() - start) * 1000, 2)
            if path in SILENT_ACCESS_LOG_PATHS and status_code < 400:
                return
            if status_code >= 500:
                log_fn = self._logger.error
            elif status_code >= 400:
                log_fn = self._logger.warning
            else:
                log_fn = self._logger.info
            log_fn(
                "HTTP request completed",
                extra={
                    "request_id": request_id,
                    "method": method,
                    "path": path,
                    "status": status_code,
                    "duration_ms": duration_ms,
                },
            )
        finally:
            _request_id_var.reset(token)
