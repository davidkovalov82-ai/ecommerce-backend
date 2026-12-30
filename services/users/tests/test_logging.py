"""Тесты JSON-логирования, маскирования секретов/ПДн и проброса request_id для Users."""

import json
import logging
from unittest.mock import MagicMock

from fastapi.testclient import TestClient

from app.logging_config import (
    JsonLogFormatter,
    clear_request_id,
    configure_logging,
    get_request_id,
    redact_sensitive_text,
    request_id_context,
)
from app.main import app
from app.publisher import RabbitMQUserEventPublisher


def _make_record(
    msg: str, level: int = logging.INFO, **extra: object
) -> logging.LogRecord:
    record = logging.LogRecord(
        name="users.test",
        level=level,
        pathname=__file__,
        lineno=1,
        msg=msg,
        args=(),
        exc_info=None,
    )
    for k, v in extra.items():
        setattr(record, k, v)
    return record


def test_json_formatter_fields_utc_and_single_line_traceback() -> None:
    fmt = JsonLogFormatter(service="users", component="api")
    with request_id_context("req-users-12345"):
        line = fmt.format(
            _make_record(
                "HTTP request completed",
                method="GET",
                path="/users/me?token=secret_query",
                status=200,
                duration_ms=12.5,
            )
        )
    assert "\n" not in line
    data = json.loads(line)
    assert data["timestamp"].endswith("Z")
    assert data["level"] == "INFO"
    assert data["service"] == "users"
    assert data["component"] == "api"
    assert data["message"] == "HTTP request completed"
    assert data["request_id"] == "req-users-12345"
    assert data["method"] == "GET"
    assert data["path"] == "/users/me"
    assert "secret_query" not in data["path"]
    assert data["status"] == 200
    assert data["duration_ms"] == 12.5
    assert get_request_id() is None

    try:
        raise ValueError("boom password=SuperSecretPassword123!")
    except ValueError:
        import sys

        rec = _make_record("failed", level=logging.ERROR)
        rec.exc_info = sys.exc_info()
        tb_line = fmt.format(rec)
    assert "\n" not in tb_line
    tb_data = json.loads(tb_line)
    assert "traceback" in tb_data
    assert "SuperSecretPassword123!" not in tb_data["traceback"]


def test_redact_sensitive_text_masks_secrets_and_pii() -> None:
    raw = (
        '{"password": "MySecretPassword123!", "reset_code": "123456"} '
        "Authorization: Bearer abc.def.ghi "
        "token=eyJhbGciOiJSUzI1NiJ9.eyJzdWIiOiIxMjM0NSJ9.signature12345 "
        "X-Internal-Token: internal-secret-val "
        "Cookie: session=cookie-secret "
        "sk_test_51AbCdEf123456 whsec_1234567890abcdef "
        "-----BEGIN PRIVATE KEY-----\nMIIEvQIBADAN\n-----END PRIVATE KEY----- "
        "card 4242 4242 4242 4242 email=alice.smith@example.com phone=+359888100200 "
        "url=/auth/password-reset/confirm?token=raw-reset-token"
    )
    redacted = redact_sensitive_text(raw)
    for forbidden in (
        "MySecretPassword123!",
        "123456",
        "abc.def.ghi",
        "eyJhbGciOiJSUzI1NiJ9",
        "internal-secret-val",
        "cookie-secret",
        "sk_test_51AbCdEf123456",
        "whsec_1234567890abcdef",
        "MIIEvQIBADAN",
        "4242 4242 4242 4242",
        "alice.smith@example.com",
        "+359888100200",
        "raw-reset-token",
    ):
        assert forbidden not in redacted, f"Secret leaked: {forbidden}"
    assert "a***@example.com" in redacted
    assert "+35***00" in redacted


def test_log_level_and_health_suppression(caplog: object) -> None:
    configure_logging("users", "api", level="WARNING")
    try:
        assert logging.getLogger().level == logging.WARNING
        assert logging.getLogger("uvicorn.access").disabled is True
    finally:
        configure_logging("users", "api", level="INFO")

    clear_request_id()
    client = TestClient(app)
    with caplog.at_level(logging.INFO):  # type: ignore[attr-defined]
        r_health = client.get("/health/live")
        assert r_health.status_code == 200
        assert r_health.headers.get("X-Request-ID")
        assert not [
            r
            for r in caplog.records  # type: ignore[attr-defined]
            if r.name == "users.http"
        ]

        r_not_found = client.get(
            "/does-not-exist?token=query-secret",
            headers={"X-Request-ID": "valid-req-id-99"},
        )
        assert r_not_found.status_code == 404
        assert r_not_found.headers["X-Request-ID"] == "valid-req-id-99"
    assert get_request_id() is None
    http_records = [
        r
        for r in caplog.records  # type: ignore[attr-defined]
        if r.name == "users.http"
    ]
    assert len(http_records) == 1
    assert http_records[0].request_id == "valid-req-id-99"
    assert http_records[0].path == "/does-not-exist"


def test_invalid_request_id_replaced_and_context_cleared() -> None:
    client = TestClient(app)
    r = client.get("/health/live", headers={"X-Request-ID": "bad id!"})
    assert r.status_code == 200
    rid = r.headers["X-Request-ID"]
    assert rid != "bad id!"
    assert len(rid) >= 8
    assert get_request_id() is None


def test_user_publisher_sets_amqp_header_without_changing_body() -> None:
    pub = RabbitMQUserEventPublisher(
        host="localhost",
        port=5672,
        user="u",
        password="p",
        exchange="users.events",
    )
    mock_channel = MagicMock()
    pub._ensure_channel = MagicMock(return_value=mock_channel)  # type: ignore[method-assign]
    pub._topology_declared = True

    envelope = {"event_id": "evt-1", "event_type": "user.blocked", "user_id": 7}
    with request_id_context("req-user-amqp-1"):
        pub.publish_event(routing_key="user.blocked", envelope=envelope)

    call_kwargs = mock_channel.basic_publish.call_args.kwargs
    assert json.loads(call_kwargs["body"].decode("utf-8")) == envelope
    assert call_kwargs["properties"].headers == {"x-request-id": "req-user-amqp-1"}
    assert get_request_id() is None
