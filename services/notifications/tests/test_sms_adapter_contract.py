"""Контрактни тестове на Twilio SMS адаптера без реални платени изпращания."""

import base64
from urllib.parse import parse_qs

import httpx
import pytest

from app.config import Settings
from app.sms_sender import SmsDeliveryError, TwilioSmsProvider


def test_twilio_sms_adapter_contract_request_and_response() -> None:
    """Проверява точния HTTP контракт към Twilio Messages API без реална мрежа."""
    captured: list[httpx.Request] = []

    def _handler(request: httpx.Request) -> httpx.Response:
        captured.append(request)
        return httpx.Response(
            201,
            json={"sid": "SM1234567890abcdef", "status": "queued"},
        )

    provider = TwilioSmsProvider(
        mode="test",
        api_base_url="https://twilio.mock.local",
        account_sid="ACtestaccountsid123",
        auth_token="secret-token-xyz",
        from_number="+359888000111",
        transport=httpx.MockTransport(_handler),
    )

    res = provider.send_sms(
        to_phone="+359888999000",
        message="Order #42 paid",
        idempotency_key="evt-42:sms",
    )

    assert res.provider == "twilio"
    assert res.provider_message_id == "SM1234567890abcdef"
    assert res.status == "queued"

    assert len(captured) == 1
    req = captured[0]
    assert req.method == "POST"
    assert (
        str(req.url)
        == "https://twilio.mock.local/2010-04-01/Accounts/ACtestaccountsid123/Messages.json"
    )
    assert req.headers["Idempotency-Key"] == "evt-42:sms"

    expected_basic = base64.b64encode(b"ACtestaccountsid123:secret-token-xyz").decode()
    assert req.headers["Authorization"] == f"Basic {expected_basic}"

    form = parse_qs(req.content.decode("utf-8"))
    assert form["To"] == ["+359888999000"]
    assert form["From"] == ["+359888000111"]
    assert form["Body"] == ["Order #42 paid"]


def test_twilio_sms_adapter_redacts_pii_and_secrets_on_error() -> None:
    """При 4xx/5xx от провайдъра грешката не разкрива телефонния номер или токена."""

    def _fail_handler(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(400, json={"code": 21211, "message": "Invalid phone"})

    provider = TwilioSmsProvider(
        mode="test",
        api_base_url="https://twilio.mock.local",
        account_sid="ACtest",
        auth_token="super-secret-token",
        from_number="+359888000111",
        transport=httpx.MockTransport(_fail_handler),
    )

    with pytest.raises(SmsDeliveryError) as exc_info:
        provider.send_sms(
            to_phone="+359888123987",
            message="Test",
            idempotency_key="k1",
        )

    err_msg = str(exc_info.value)
    assert "twilio_http_400:code=21211" == err_msg
    assert "+359888123987" not in err_msg
    assert "super-secret-token" not in err_msg


def test_twilio_sms_test_mode_avoids_paid_calls_and_live_mode_validates_config() -> (
    None
):
    """Тестовият режим не прави платени заявки, а live режимът изисква реални HTTPS настройки."""
    provider = TwilioSmsProvider(mode="test", api_base_url="")
    res = provider.send_sms(
        to_phone="+359888111222",
        message="Order #1 paid",
        idempotency_key="evt-1:sms",
    )
    assert res.provider == "twilio_test"
    assert res.status == "test_accepted"
    assert res.provider_message_id.startswith("SM_TEST_")

    with pytest.raises(ValueError, match="https://"):
        Settings(sms_mode="live", sms_api_base_url="http://insecure.example.com")

    with pytest.raises(ValueError, match="SMS_FROM_NUMBER"):
        Settings(
            sms_mode="live",
            sms_api_base_url="https://api.twilio.com",
            sms_account_sid="AC_TEST_LIVE_ACCOUNT_SID",
            sms_auth_token="real-secret-token",
            sms_from_number="",
        )

    with pytest.raises(ValueError, match="SMS_FROM_NUMBER"):
        Settings(
            sms_mode="live",
            sms_api_base_url="https://api.twilio.com",
            sms_account_sid="AC_TEST_LIVE_ACCOUNT_SID",
            sms_auth_token="real-secret-token",
            sms_from_number="+359888000000",
        )

    live_ok = Settings(
        sms_mode="live",
        sms_api_base_url="https://api.twilio.com",
        sms_account_sid="AC_TEST_LIVE_ACCOUNT_SID",
        sms_auth_token="real-secret-token",
        sms_from_number="+359888123456",
    )
    assert live_ok.sms_mode == "live"
    assert live_ok.sms_from_number == "+359888123456"


@pytest.mark.parametrize(
    ("status_code", "error_code", "expected_retryable", "expected_kind"),
    [
        (429, 20429, True, "rate_limited"),
        (500, None, True, "provider_5xx"),
        (503, None, True, "provider_5xx"),
        (400, 21211, False, "invalid_recipient"),
        (401, 20003, False, "auth_error"),
        (403, 20003, False, "auth_error"),
    ],
)
def test_twilio_error_classification(
    status_code: int,
    error_code: int | None,
    expected_retryable: bool,
    expected_kind: str,
    caplog: pytest.LogCaptureFixture,
) -> None:
    import logging

    payload = {"code": error_code} if error_code is not None else {}
    provider = TwilioSmsProvider(
        mode="test",
        api_base_url="https://twilio.mock.local",
        account_sid="ACtest",
        auth_token="ultra-secret-twilio-tok",
        from_number="+359888000111",
        transport=httpx.MockTransport(
            lambda _r: httpx.Response(status_code, json=payload)
        ),
    )
    with caplog.at_level(logging.ERROR), pytest.raises(SmsDeliveryError) as exc_info:
        provider.send_sms(
            to_phone="+359888123987",
            message="Order #7",
            idempotency_key="k7",
        )
    assert exc_info.value.retryable is expected_retryable
    assert exc_info.value.error_kind == expected_kind
    assert "ultra-secret-twilio-tok" not in str(exc_info.value)
    assert "ultra-secret-twilio-tok" not in caplog.text
    assert "+359888123987" not in caplog.text
    if expected_kind == "auth_error":
        assert any(r.levelno == logging.ERROR for r in caplog.records)


def test_twilio_worker_retry_and_permanent_failure_metrics(
    session_factory: object,
    caplog: pytest.LogCaptureFixture,
) -> None:
    import datetime
    import logging
    import uuid

    from app import metrics
    from app.contracts import ValidatedEvent
    from app.repository import NotificationRepository
    from app.worker import DeliveryWorker

    # 1. Временная 429 -> повтор и 1 доставка без дублей
    calls = 0

    def _flaky_429(_req: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        if calls == 1:
            return httpx.Response(429, json={"code": 20429})
        return httpx.Response(201, json={"sid": "SM_OK_429", "status": "queued"})

    t0 = datetime.datetime.now(datetime.UTC)
    with session_factory() as session:  # type: ignore[operator]
        NotificationRepository(session).ingest_event(
            ValidatedEvent(
                event_id=str(uuid.uuid4()),
                event_type="order.paid",
                event_version=1,
                occurred_at=t0,
                order_id=429,
                shipment_id=None,
                customer_email=None,
                customer_phone="+359888111222",
                payload={
                    "order_id": 429,
                    "total_minor": 900,
                    "currency": "EUR",
                    "customer_phone": "+359888111222",
                },
            ),
            email_max_attempts=5,
            sms_max_attempts=3,
            now=t0,
        )
        session.commit()

    worker_429 = DeliveryWorker(
        session_factory=session_factory,  # type: ignore[arg-type]
        sms_sender=TwilioSmsProvider(
            mode="test",
            api_base_url="https://twilio.mock.local",
            account_sid="ACtest",
            auth_token="tok-429-secret",
            from_number="+359888000111",
            transport=httpx.MockTransport(_flaky_429),
        ),
        sms_retry_delay_seconds=1,
    )
    assert worker_429.process_once(now=t0)["retried"] == 1
    assert worker_429.process_once(now=t0 + datetime.timedelta(seconds=2))["sent"] == 1
    assert calls == 2

    # 2. Постоянная 400 (неверный номер) -> 1 попытка, сразу failed
    before_inv = metrics.NOTIFICATION_DELIVERIES_FAILED_TOTAL.labels(
        channel="sms", reason="invalid_recipient"
    )._value.get()
    with session_factory() as session:  # type: ignore[operator]
        NotificationRepository(session).ingest_event(
            ValidatedEvent(
                event_id=str(uuid.uuid4()),
                event_type="order.paid",
                event_version=1,
                occurred_at=t0,
                order_id=400,
                shipment_id=None,
                customer_email=None,
                customer_phone="+359888000001",
                payload={
                    "order_id": 400,
                    "total_minor": 900,
                    "currency": "EUR",
                    "customer_phone": "+359888000001",
                },
            ),
            email_max_attempts=5,
            sms_max_attempts=3,
            now=t0,
        )
        session.commit()
    worker_400 = DeliveryWorker(
        session_factory=session_factory,  # type: ignore[arg-type]
        sms_sender=TwilioSmsProvider(
            mode="test",
            api_base_url="https://twilio.mock.local",
            account_sid="ACtest",
            auth_token="tok-400-secret",
            from_number="+359888000111",
            transport=httpx.MockTransport(
                lambda _r: httpx.Response(400, json={"code": 21211})
            ),
        ),
    )
    stats_400 = worker_400.process_once(now=t0)
    assert stats_400["failed"] == 1
    assert stats_400["retried"] == 0
    assert (
        metrics.NOTIFICATION_DELIVERIES_FAILED_TOTAL.labels(
            channel="sms", reason="invalid_recipient"
        )._value.get()
        == before_inv + 1
    )

    # 3. Ошибка авторизации 401 -> метрика auth_error + ERROR в логе без секрета
    before_auth = metrics.NOTIFICATION_PROVIDER_AUTH_ERRORS_TOTAL.labels(
        channel="sms", provider="twilio"
    )._value.get()
    with session_factory() as session:  # type: ignore[operator]
        NotificationRepository(session).ingest_event(
            ValidatedEvent(
                event_id=str(uuid.uuid4()),
                event_type="order.paid",
                event_version=1,
                occurred_at=t0,
                order_id=401,
                shipment_id=None,
                customer_email=None,
                customer_phone="+359888000002",
                payload={
                    "order_id": 401,
                    "total_minor": 900,
                    "currency": "EUR",
                    "customer_phone": "+359888000002",
                },
            ),
            email_max_attempts=5,
            sms_max_attempts=3,
            now=t0,
        )
        session.commit()
    secret_tok = "tok-401-ultra-secret-xyz"
    worker_401 = DeliveryWorker(
        session_factory=session_factory,  # type: ignore[arg-type]
        sms_sender=TwilioSmsProvider(
            mode="test",
            api_base_url="https://twilio.mock.local",
            account_sid="ACtest",
            auth_token=secret_tok,
            from_number="+359888000111",
            transport=httpx.MockTransport(
                lambda _r: httpx.Response(401, json={"code": 20003})
            ),
        ),
    )
    with caplog.at_level(logging.ERROR):
        stats_401 = worker_401.process_once(now=t0)
    assert stats_401["failed"] == 1
    assert (
        metrics.NOTIFICATION_PROVIDER_AUTH_ERRORS_TOTAL.labels(
            channel="sms", provider="twilio"
        )._value.get()
        == before_auth + 1
    )
    assert secret_tok not in caplog.text
    assert any(r.levelno == logging.ERROR for r in caplog.records)
