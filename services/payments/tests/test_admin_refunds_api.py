"""Тестове за /admin/refunds API и новите Stripe return URL настройки по подразбиране."""

from __future__ import annotations

import datetime
from typing import Any
from unittest.mock import MagicMock

import jwt
import pytest
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from app.config import ApiSettings, settings
from app.dependencies import get_stripe_client, get_users_client
from app.main import app
from app.models import (
    PaymentAttempt,
    PaymentRefund,
    PaymentRefundAuditLog,
    StripeCheckoutSession,
)
from app.stripe_client import StripeClient
from app.users_client import RemoteUserInfo, UsersClient, UsersServiceUnavailableError

_PRIV = rsa.generate_private_key(public_exponent=65537, key_size=2048)
_PRIV_PEM = _PRIV.private_bytes(
    encoding=serialization.Encoding.PEM,
    format=serialization.PrivateFormat.PKCS8,
    encryption_algorithm=serialization.NoEncryption(),
).decode("utf-8")
_PUB_PEM = (
    _PRIV.public_key()
    .public_bytes(
        encoding=serialization.Encoding.PEM,
        format=serialization.PublicFormat.SubjectPublicKeyInfo,
    )
    .decode("utf-8")
)


def _mint_token(user_id: int, role: str, token_version: int = 0) -> str:
    now = datetime.datetime.now(datetime.UTC)
    payload = {
        "sub": str(user_id),
        "role": role,
        "email": f"{role}{user_id}@example.com",
        "token_version": token_version,
        "iss": "ecommerce-users",
        "aud": "ecommerce",
        "iat": int(now.timestamp()),
        "exp": int((now + datetime.timedelta(minutes=15)).timestamp()),
    }
    return jwt.encode(payload, _PRIV_PEM, algorithm="RS256")


def test_default_stripe_return_urls() -> None:
    cfg = ApiSettings(
        db_password="pw",
        internal_auth_token="tok-1234567890",
        _env_file=None,
    )
    assert (
        cfg.stripe_success_url
        == "http://localhost:3000/checkout/success?order_id={order_id}"
    )
    assert (
        cfg.stripe_cancel_url
        == "http://localhost:3000/checkout/cancel?order_id={order_id}"
    )


def test_admin_refunds_access_control(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(settings, "jwt_public_key", _PUB_PEM)
    client = TestClient(app)

    # Без токен -> 401
    assert client.get("/admin/refunds").status_code == 401
    assert (
        client.post("/admin/refunds/1/retry", json={"reason": "check"}).status_code
        == 401
    )

    # customer -> 403
    mock_users = MagicMock(spec=UsersClient)
    mock_users.get_user_status.return_value = RemoteUserInfo(
        id=2, email="c@example.com", role="customer", status="active", token_version=0
    )
    app.dependency_overrides[get_users_client] = lambda: mock_users
    try:
        cust_hdr = {"Authorization": f"Bearer {_mint_token(2, 'customer', 0)}"}
        assert client.get("/admin/refunds", headers=cust_hdr).status_code == 403
        assert (
            client.post(
                "/admin/refunds/1/retry", json={"reason": "check"}, headers=cust_hdr
            ).status_code
            == 403
        )

        # Отозван token_version -> 401
        mock_users.get_user_status.return_value = RemoteUserInfo(
            id=1, email="a@example.com", role="admin", status="active", token_version=5
        )
        stale_hdr = {"Authorization": f"Bearer {_mint_token(1, 'admin', 0)}"}
        assert client.get("/admin/refunds", headers=stale_hdr).status_code == 401

        # Блокиран admin -> 403
        mock_users.get_user_status.return_value = RemoteUserInfo(
            id=1, email="a@example.com", role="admin", status="blocked", token_version=0
        )
        blk_hdr = {"Authorization": f"Bearer {_mint_token(1, 'admin', 0)}"}
        assert client.get("/admin/refunds", headers=blk_hdr).status_code == 403

        # Недостъпен Users -> 503
        mock_users.get_user_status.side_effect = UsersServiceUnavailableError("down")
        assert client.get("/admin/refunds", headers=blk_hdr).status_code == 503
    finally:
        app.dependency_overrides.pop(get_users_client, None)


def test_admin_refunds_inspect_and_retry_no_double_refund(
    db_session: Session,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(settings, "jwt_public_key", _PUB_PEM)
    now = datetime.datetime.now(datetime.UTC)

    attempt = PaymentAttempt(
        order_id=777,
        attempt_key="attempt-777",
        amount_minor=2500,
        currency="EUR",
        status="succeeded",
        created_at=now,
        updated_at=now,
    )
    db_session.add(attempt)
    db_session.flush()
    db_session.add(
        StripeCheckoutSession(
            payment_attempt_id=attempt.id,
            order_id=777,
            amount_minor=2500,
            currency="EUR",
            idempotency_key="cs-idem-777",
            stripe_session_id="cs_test_777",
            stripe_payment_intent_id="pi_test_777",
            checkout_url="https://checkout.stripe.test/777",
            status="completed",
            created_at=now,
            updated_at=now,
        )
    )
    db_session.add(
        PaymentRefund(
            order_id=777,
            payment_attempt_id=attempt.id,
            idempotency_key="refund-777",
            amount_minor=2500,
            currency="EUR",
            status="failed",
            stripe_payment_intent_id="pi_test_777",
            stripe_refund_id=None,
            retry_count=1,
            last_error="temporary outage",
            created_at=now,
            updated_at=now,
        )
    )
    db_session.commit()

    # Fake Stripe client: tracks create_refund calls
    created_calls: list[dict[str, Any]] = []
    stripe_refunds: list[dict[str, Any]] = []

    fake_stripe = MagicMock(spec=StripeClient)
    fake_stripe.list_refunds.side_effect = lambda *, payment_intent, limit=100: list(
        stripe_refunds
    )

    def _create_refund(
        *,
        payment_intent: str,
        amount: int,
        idempotency_key: str,
        metadata: dict[str, str],
    ) -> dict[str, Any]:
        created_calls.append(
            {
                "payment_intent": payment_intent,
                "amount": amount,
                "idempotency_key": idempotency_key,
                "metadata": metadata,
            }
        )
        rec = {
            "id": "re_created_777",
            "payment_intent": payment_intent,
            "amount": amount,
            "currency": "eur",
            "status": "succeeded",
        }
        stripe_refunds.append(rec)
        return rec

    fake_stripe.create_refund.side_effect = _create_refund

    mock_users = MagicMock(spec=UsersClient)
    mock_users.get_user_status.return_value = RemoteUserInfo(
        id=99,
        email="admin99@example.com",
        role="admin",
        status="active",
        token_version=0,
    )

    app.dependency_overrides[get_users_client] = lambda: mock_users
    app.dependency_overrides[get_stripe_client] = lambda: fake_stripe
    try:
        client = TestClient(app)
        hdr = {"Authorization": f"Bearer {_mint_token(99, 'admin', 0)}"}

        # GET /admin/refunds
        listed = client.get("/admin/refunds", headers=hdr)
        assert listed.status_code == 200, listed.text
        assert listed.json()["count"] == 1
        assert listed.json()["items"][0]["order_id"] == 777

        # Валидация: reason задължителен, actor забранен в тялото
        assert (
            client.post("/admin/refunds/777/retry", json={}, headers=hdr).status_code
            == 422
        )
        assert (
            client.post(
                "/admin/refunds/777/retry", json={"reason": "   "}, headers=hdr
            ).status_code
            == 422
        )
        assert (
            client.post(
                "/admin/refunds/777/retry",
                json={"reason": "ok", "actor": "spoofed"},
                headers=hdr,
            ).status_code
            == 422
        )

        # Първи повторен опит -> създава 1 refund
        r1 = client.post(
            "/admin/refunds/777/retry",
            json={"reason": "Stripe outage resolved"},
            headers=hdr,
        )
        assert r1.status_code == 200, r1.text
        assert r1.json()["outcome"] == "created_refund"
        assert r1.json()["status"] == "succeeded"
        assert len(created_calls) == 1

        # Втори опит -> НЕ създава втори возврат
        r2 = client.post(
            "/admin/refunds/777/retry",
            json={"reason": "Double click"},
            headers=hdr,
        )
        assert r2.status_code == 200, r2.text
        assert r2.json()["outcome"] == "already_succeeded"
        assert r2.json()["created_new_refund"] is False
        assert len(created_calls) == 1

        # Audit log пази actor от токена ("admin:99")
        logs = db_session.query(PaymentRefundAuditLog).all()
        assert all(log.actor == "admin:99" for log in logs)
    finally:
        app.dependency_overrides.pop(get_users_client, None)
        app.dependency_overrides.pop(get_stripe_client, None)


def test_admin_refunds_succeeded_with_historical_discrepancy_excluded_from_attention(
    db_session: Session,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Успешно завършил возврат със старо расхождение не е в 'Требует внимания', но остава в 'include_all' и БД."""
    from app.models import PaymentDiscrepancy

    monkeypatch.setattr(settings, "jwt_public_key", _PUB_PEM)
    now = datetime.datetime.now(datetime.UTC)

    attempt = PaymentAttempt(
        order_id=881,
        attempt_key="attempt-881",
        amount_minor=3200,
        currency="EUR",
        status="succeeded",
        created_at=now - datetime.timedelta(minutes=5),
        updated_at=now,
    )
    db_session.add(attempt)
    db_session.flush()
    db_session.add(
        PaymentRefund(
            order_id=881,
            payment_attempt_id=attempt.id,
            idempotency_key="refund-881",
            amount_minor=3200,
            currency="EUR",
            status="succeeded",
            stripe_payment_intent_id="pi_test_881",
            stripe_refund_id="re_test_881",
            retry_count=1,
            last_error=None,
            completed_at=now,
            created_at=now - datetime.timedelta(minutes=4),
            updated_at=now,
        )
    )
    db_session.add(
        PaymentDiscrepancy(
            source="refund",
            reason="stripe_refund_failed",
            order_id=881,
            payment_attempt_id=attempt.id,
            expected_amount_minor=3200,
            expected_currency="EUR",
            details={"old": True},
            created_at=now - datetime.timedelta(minutes=3),
        )
    )
    db_session.add(
        PaymentDiscrepancy(
            source="refund",
            reason="late_refund_succeeded_after_failure",
            order_id=881,
            payment_attempt_id=attempt.id,
            expected_amount_minor=3200,
            actual_amount_minor=3200,
            expected_currency="EUR",
            actual_currency="EUR",
            details={},
            created_at=now,
        )
    )
    db_session.commit()

    mock_users = MagicMock(spec=UsersClient)
    mock_users.get_user_status.return_value = RemoteUserInfo(
        id=99,
        email="admin99@example.com",
        role="admin",
        status="active",
        token_version=0,
    )
    app.dependency_overrides[get_users_client] = lambda: mock_users
    try:
        client = TestClient(app)
        hdr = {"Authorization": f"Bearer {_mint_token(99, 'admin', 0)}"}

        attention = client.get("/admin/refunds", headers=hdr)
        assert attention.status_code == 200, attention.text
        assert attention.json()["count"] == 0
        assert attention.json()["items"] == []

        all_resp = client.get("/admin/refunds?include_all=true", headers=hdr)
        assert all_resp.status_code == 200, all_resp.text
        assert all_resp.json()["count"] == 1
        item = all_resp.json()["items"][0]
        assert item["order_id"] == 881
        assert item["status"] == "succeeded"
        assert {d["reason"] for d in item["discrepancies"]} == {
            "stripe_refund_failed",
            "late_refund_succeeded_after_failure",
        }
        assert (
            db_session.query(PaymentDiscrepancy)
            .filter(PaymentDiscrepancy.order_id == 881)
            .count()
            == 2
        )
    finally:
        app.dependency_overrides.pop(get_users_client, None)


def test_admin_refunds_succeeded_with_unresolved_amount_mismatch_requires_attention(
    db_session: Session,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Нерешено расхождение по сума при succeeded возврат остава в 'Требует внимания'."""
    from app.models import PaymentDiscrepancy

    monkeypatch.setattr(settings, "jwt_public_key", _PUB_PEM)
    now = datetime.datetime.now(datetime.UTC)

    attempt = PaymentAttempt(
        order_id=882,
        attempt_key="attempt-882",
        amount_minor=5000,
        currency="EUR",
        status="succeeded",
        created_at=now - datetime.timedelta(minutes=5),
        updated_at=now,
    )
    db_session.add(attempt)
    db_session.flush()
    db_session.add(
        PaymentRefund(
            order_id=882,
            payment_attempt_id=attempt.id,
            idempotency_key="refund-882",
            amount_minor=5000,
            currency="EUR",
            status="succeeded",
            stripe_payment_intent_id="pi_test_882",
            stripe_refund_id="re_test_882",
            retry_count=0,
            last_error=None,
            completed_at=now,
            created_at=now - datetime.timedelta(minutes=4),
            updated_at=now,
        )
    )
    db_session.add(
        PaymentDiscrepancy(
            source="refund",
            reason="refund_amount_mismatch",
            order_id=882,
            payment_attempt_id=attempt.id,
            expected_amount_minor=5000,
            actual_amount_minor=2500,
            expected_currency="EUR",
            actual_currency="EUR",
            details={"evaluation_kind": "amount_mismatch"},
            created_at=now - datetime.timedelta(minutes=1),
        )
    )
    db_session.commit()

    mock_users = MagicMock(spec=UsersClient)
    mock_users.get_user_status.return_value = RemoteUserInfo(
        id=99,
        email="admin99@example.com",
        role="admin",
        status="active",
        token_version=0,
    )
    app.dependency_overrides[get_users_client] = lambda: mock_users
    try:
        client = TestClient(app)
        hdr = {"Authorization": f"Bearer {_mint_token(99, 'admin', 0)}"}

        attention = client.get("/admin/refunds", headers=hdr)
        assert attention.status_code == 200, attention.text
        assert attention.json()["count"] == 1
        item = attention.json()["items"][0]
        assert item["order_id"] == 882
        assert item["discrepancies"][0]["reason"] == "refund_amount_mismatch"
    finally:
        app.dependency_overrides.pop(get_users_client, None)
