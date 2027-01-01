"""Тесты обработки архивных товаров в Orders и удаления create_access_token из app."""

import uuid
from unittest.mock import MagicMock

from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from app.main import app
from app.modules.accounts import tokens as tokens_module
from app.modules.orders.dependencies import get_payments_client
from app.modules.orders.payments_client import CancelPaymentResult, PaymentsClient
from tests.auth_helpers import create_test_access_token
from tests.mock_clients import shared_catalog_client
from tests.orders.helpers import (
    ORDER_PAYLOAD,
    _add_to_cart,
    _create_order,
    _create_product,
    _create_user_and_token,
)

client = TestClient(app)


def test_create_access_token_removed_from_app_module() -> None:
    """Производственный код Orders не должен содержать create_access_token."""
    assert not hasattr(tokens_module, "create_access_token")
    assert hasattr(tokens_module, "decode_access_token")
    tok = create_test_access_token(user_id=42, role="customer", email="t@example.com")
    assert isinstance(tok, str) and len(tok) > 20


def test_checkout_rejects_archived_product(db_session: Session) -> None:
    """Оформление заказа с архивированным товаром отклоняется с 409."""
    user, token = _create_user_and_token(db_session, email="arch_buy@example.com")
    product = _create_product(db_session, title="Old Book", price_minor=1500, stock=5)
    assert product.id is not None
    _add_to_cart(db_session, user_id=user.id, product_id=product.id, quantity=1)

    shared_catalog_client.update_product_field(product.id, "is_archived", True)

    resp = client.post(
        "/orders",
        json=ORDER_PAYLOAD,
        headers={
            "Authorization": f"Bearer {token}",
            "Idempotency-Key": str(uuid.uuid4()),
        },
    )
    assert resp.status_code == 409


def test_existing_order_with_archived_product_reads_and_cancels(
    db_session: Session,
) -> None:
    """Старый заказ с товаром, архивированным позже, продолжает читаться и отменяться."""
    mock_payments = MagicMock(spec=PaymentsClient)
    mock_payments.cancel_order_payment.return_value = CancelPaymentResult(
        status="can_cancel",
        action="no_session",
    )
    app.dependency_overrides[get_payments_client] = lambda: mock_payments
    try:
        user, token = _create_user_and_token(db_session, email="arch_hist@example.com")
        product = _create_product(
            db_session, title="Legacy Item", price_minor=2000, stock=5
        )
        assert product.id is not None
        order = _create_order(
            db_session,
            user_id=user.id,
            product=product,
            quantity=2,
            status="pending_payment",
        )

        shared_catalog_client.update_product_field(product.id, "is_archived", True)
        shared_catalog_client.update_product_field(product.id, "active", False)

        headers = {"Authorization": f"Bearer {token}"}
        detail = client.get(f"/orders/{order.id}", headers=headers)
        assert detail.status_code == 200
        assert detail.json()["items"][0]["product_title"] == "Legacy Item"

        cancel_resp = client.post(f"/orders/{order.id}/cancel", headers=headers)
        assert cancel_resp.status_code == 200
        assert cancel_resp.json()["status"] == "cancelled"
    finally:
        app.dependency_overrides.pop(get_payments_client, None)
