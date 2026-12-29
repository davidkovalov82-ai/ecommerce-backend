"""Тестове за конфигурацията на Stripe и проверката на webhook подписа."""

import json

import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError
from sqlalchemy.orm import Session

from app.config import Settings, settings
from app.dependencies import get_db_session
from app.main import app
from tests.helpers import TEST_WEBHOOK_SECRET, generate_stripe_signature


def _sample_webhook_payload(event_id: str = "evt_sig_test_1") -> bytes:
    return json.dumps(
        {
            "id": event_id,
            "type": "payment_intent.created",
            "livemode": False,
            "created": 1700000000,
            "data": {"object": {"id": "pi_test_1", "metadata": {}}},
        }
    ).encode("utf-8")


@pytest.mark.parametrize("secret", [None, "", "   "])
def test_webhook_rejected_when_secret_empty(
    db_session: Session,
    monkeypatch: pytest.MonkeyPatch,
    secret: str | None,
) -> None:
    monkeypatch.setattr(settings, "stripe_webhook_secret", secret)

    def override_session():
        yield db_session

    app.dependency_overrides[get_db_session] = override_session
    try:
        payload = _sample_webhook_payload()
        sig = generate_stripe_signature(payload, secret=TEST_WEBHOOK_SECRET)
        with TestClient(app) as tc:
            resp = tc.post(
                "/webhooks/stripe",
                content=payload,
                headers={"Stripe-Signature": sig, "Content-Type": "application/json"},
            )
        assert resp.status_code == 503
        assert resp.json()["detail"]["code"] == "STRIPE_NOT_CONFIGURED"
    finally:
        app.dependency_overrides.clear()


def test_webhook_rejected_when_signature_invalid(
    db_session: Session,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(settings, "stripe_webhook_secret", TEST_WEBHOOK_SECRET)

    def override_session():
        yield db_session

    app.dependency_overrides[get_db_session] = override_session
    try:
        payload = _sample_webhook_payload("evt_sig_bad_1")
        with TestClient(app) as tc:
            resp = tc.post(
                "/webhooks/stripe",
                content=payload,
                headers={
                    "Stripe-Signature": "t=1700000000,v1=deadbeef",
                    "Content-Type": "application/json",
                },
            )
        assert resp.status_code == 400
        assert resp.json()["detail"]["code"] == "INVALID_STRIPE_SIGNATURE"
    finally:
        app.dependency_overrides.clear()


def test_webhook_accepted_when_signature_valid(
    db_session: Session,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(settings, "stripe_webhook_secret", TEST_WEBHOOK_SECRET)

    def override_session():
        yield db_session

    app.dependency_overrides[get_db_session] = override_session
    try:
        payload = _sample_webhook_payload("evt_sig_ok_1")
        sig = generate_stripe_signature(payload, secret=TEST_WEBHOOK_SECRET)
        with TestClient(app) as tc:
            resp = tc.post(
                "/webhooks/stripe",
                content=payload,
                headers={"Stripe-Signature": sig, "Content-Type": "application/json"},
            )
        assert resp.status_code == 200
        assert resp.json()["status"] == "ignored"
    finally:
        app.dependency_overrides.clear()


def test_stripe_settings_test_mode_allows_missing_keys() -> None:
    s = Settings(
        stripe_mode="test",
        stripe_secret_key=None,
        stripe_webhook_secret=None,
        _env_file=None,
    )
    assert s.stripe_secret_key is None
    assert s.stripe_webhook_secret is None


def test_stripe_settings_live_mode_requires_keys() -> None:
    with pytest.raises(ValidationError, match="STRIPE_SECRET_KEY"):
        Settings(
            stripe_mode="live",
            stripe_secret_key=None,
            stripe_webhook_secret="whsec_live_test",
            stripe_success_url="https://example.com/ok/{order_id}",
            stripe_cancel_url="https://example.com/cancel/{order_id}",
            _env_file=None,
        )

    with pytest.raises(ValidationError, match="STRIPE_WEBHOOK_SECRET"):
        Settings(
            stripe_mode="live",
            stripe_secret_key="sk_live_test_123",
            stripe_webhook_secret="",
            stripe_success_url="https://example.com/ok/{order_id}",
            stripe_cancel_url="https://example.com/cancel/{order_id}",
            _env_file=None,
        )

    live_ok = Settings(
        stripe_mode="live",
        stripe_secret_key="sk_live_test_123",
        stripe_webhook_secret="whsec_live_test",
        stripe_success_url="https://example.com/ok/{order_id}",
        stripe_cancel_url="https://example.com/cancel/{order_id}",
        _env_file=None,
    )
    assert live_ok.stripe_mode == "live"
