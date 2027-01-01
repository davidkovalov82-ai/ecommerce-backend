"""Тесты подтверждения доставки, возвратов оплаченных заказов, гонки отмены/отправки и email outbox."""

import datetime
import threading
import uuid
from concurrent.futures import ThreadPoolExecutor
from unittest.mock import MagicMock

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

from app.main import app
from app.modules.orders.models import (
    Order,
    OrderOutboxEvent,
    OrderPaymentDiscrepancy,
    Shipment,
)
from app.modules.orders.repository import OrderRepository
from app.modules.orders.service import OrderAlreadyShipped, OrderNotPaid, OrderService
from tests.mock_clients import shared_catalog_client
from tests.orders.helpers import (
    DEFAULT_SHIPPING_ADDRESS,
    _add_to_cart,
    _create_order,
    _create_product,
    _create_user_and_token,
)
from tests.payments.helpers import make_payment_event

client = TestClient(app)


def _create_paid_multi_seller_order(
    db_session: Session,
) -> tuple[Order, str, str, str, str, int, int]:
    s1, s1_tok = _create_user_and_token(
        db_session, email=f"s1_{uuid.uuid4().hex[:6]}@example.com"
    )
    s2, s2_tok = _create_user_and_token(
        db_session, email=f"s2_{uuid.uuid4().hex[:6]}@example.com"
    )
    buyer, buyer_tok = _create_user_and_token(
        db_session, email=f"buy_{uuid.uuid4().hex[:6]}@example.com"
    )
    _admin, admin_tok = _create_user_and_token(
        db_session, email=f"adm_{uuid.uuid4().hex[:6]}@example.com", role="admin"
    )

    p1 = _create_product(db_session, title="Item S1", price_minor=1500, stock=5)
    p2 = _create_product(db_session, title="Item S2", price_minor=2500, stock=5)
    assert p1.id is not None and p2.id is not None
    shared_catalog_client.update_product_field(p1.id, "seller_id", s1.id)
    shared_catalog_client.update_product_field(p2.id, "seller_id", s2.id)

    _add_to_cart(db_session, user_id=buyer.id, product_id=p1.id, quantity=1)
    _add_to_cart(db_session, user_id=buyer.id, product_id=p2.id, quantity=1)

    resp = client.post(
        "/orders",
        json={"shipping_address": DEFAULT_SHIPPING_ADDRESS},
        headers={
            "Authorization": f"Bearer {buyer_tok}",
            "Idempotency-Key": str(uuid.uuid4()),
        },
    )
    assert resp.status_code == 201, resp.text
    order_id = resp.json()["id"]

    # Подтверждаем оплату
    repo = OrderRepository(db_session)
    svc = OrderService(
        order_repository=repo,
        catalog_client=shared_catalog_client,
        session=db_session,
    )
    svc.apply_payment_event(
        make_payment_event(
            event_type="payment.succeeded",
            order_id=order_id,
            amount_minor=4000,
            currency="EUR",
        )
    )

    order = db_session.get(Order, order_id)
    assert order is not None
    shipments = repo.list_shipments_by_order_id(order.id)
    sh1 = next(sh.id for sh in shipments if sh.seller_id == s1.id)
    sh2 = next(sh.id for sh in shipments if sh.seller_id == s2.id)
    return order, s1_tok, s2_tok, buyer_tok, admin_tok, sh1, sh2


def test_delivery_confirmation_multi_seller_and_permissions(
    db_session: Session,
) -> None:
    order, s1_tok, s2_tok, buyer_tok, admin_tok, sh1, sh2 = (
        _create_paid_multi_seller_order(db_session)
    )
    _stranger, stranger_tok = _create_user_and_token(
        db_session, email="stranger_deliv@example.com"
    )

    # Попытка подтвердить неотправленную посылку -> 409
    r_unshipped = client.post(
        f"/orders/{order.id}/shipments/{sh1}/deliver",
        headers={"Authorization": f"Bearer {buyer_tok}"},
    )
    assert r_unshipped.status_code == 409
    assert r_unshipped.json()["detail"]["code"] == "SHIPMENT_NOT_SHIPPED"

    # Продавец 1 отправляет свою посылку
    assert (
        client.post(
            f"/seller/shipments/{sh1}/ship",
            headers={"Authorization": f"Bearer {s1_tok}"},
        ).status_code
        == 200
    )

    # Попытка отменить после частичной отправки -> 409 ORDER_ALREADY_SHIPPED
    r_cancel = client.post(
        f"/orders/{order.id}/cancel",
        headers={"Authorization": f"Bearer {buyer_tok}"},
    )
    assert r_cancel.status_code == 409
    assert r_cancel.json()["detail"]["code"] == "ORDER_ALREADY_SHIPPED"

    # Чужой пользователь не может подтвердить доставку -> 404
    assert (
        client.post(
            f"/orders/{order.id}/shipments/{sh1}/deliver",
            headers={"Authorization": f"Bearer {stranger_tok}"},
        ).status_code
        == 404
    )

    # Покупатель подтверждает первую посылку -> partially_delivered, заказ ещё paid
    r_d1 = client.post(
        f"/orders/{order.id}/shipments/{sh1}/deliver",
        headers={"Authorization": f"Bearer {buyer_tok}"},
    )
    assert r_d1.status_code == 200
    assert r_d1.json()["fulfillment_status"] == "partially_delivered"
    assert r_d1.json()["status"] == "paid"

    # Повторное подтверждение безопасно (идемпотентно)
    r_d1_dup = client.post(
        f"/orders/{order.id}/shipments/{sh1}/deliver",
        headers={"Authorization": f"Bearer {buyer_tok}"},
    )
    assert r_d1_dup.status_code == 200
    assert r_d1_dup.json()["fulfillment_status"] == "partially_delivered"

    # Продавец 2 отправляет вторую, админ подтверждает -> delivered + 1 order.delivered
    assert (
        client.post(
            f"/seller/shipments/{sh2}/ship",
            headers={"Authorization": f"Bearer {s2_tok}"},
        ).status_code
        == 200
    )
    r_d2 = client.post(
        f"/orders/{order.id}/shipments/{sh2}/deliver",
        headers={"Authorization": f"Bearer {admin_tok}"},
    )
    assert r_d2.status_code == 200
    assert r_d2.json()["status"] == "delivered"
    assert r_d2.json()["fulfillment_status"] == "delivered"

    # Проверяем ровно по 1 email outbox-событию order.created и order.delivered
    created_events = db_session.scalars(
        select(OrderOutboxEvent).where(
            OrderOutboxEvent.order_id == order.id,
            OrderOutboxEvent.event_type == "order.created",
        )
    ).all()
    delivered_events = db_session.scalars(
        select(OrderOutboxEvent).where(
            OrderOutboxEvent.order_id == order.id,
            OrderOutboxEvent.event_type == "order.delivered",
        )
    ).all()
    assert len(created_events) == 1
    assert len(delivered_events) == 1


def test_paid_cancel_refund_events_and_double_cancel(
    db_session: Session,
) -> None:
    user, token = _create_user_and_token(
        db_session, email=f"ref_{uuid.uuid4().hex[:6]}@example.com"
    )
    product = _create_product(db_session, title="Refund Item", price_minor=3000)
    order = _create_order(db_session, user.id, product, quantity=1, status="paid")
    sh = Shipment(order_id=order.id, seller_id=product.seller_id, status="unshipped")
    db_session.add(sh)
    db_session.commit()

    headers = {"Authorization": f"Bearer {token}"}
    r1 = client.post(f"/orders/{order.id}/cancel", headers=headers)
    assert r1.status_code == 200 and r1.json()["status"] == "refund_pending"

    # Двойная отмена безопасна и создаёт только 1 order.refund_requested
    r2 = client.post(f"/orders/{order.id}/cancel", headers=headers)
    assert r2.status_code == 200 and r2.json()["status"] == "refund_pending"

    req_events = db_session.scalars(
        select(OrderOutboxEvent).where(
            OrderOutboxEvent.order_id == order.id,
            OrderOutboxEvent.event_type == "order.refund_requested",
        )
    ).all()
    assert len(req_events) == 1

    # Неудачный возврат оставляет заказ в refund_pending и пишет discrepancy
    svc = OrderService(
        order_repository=OrderRepository(db_session),
        catalog_client=shared_catalog_client,
        session=db_session,
    )
    assert (
        svc.apply_payment_event(
            make_payment_event(
                event_type="payment.refund_failed",
                order_id=order.id,
                amount_minor=3000,
                currency="EUR",
            )
        )
        == "refund_failed"
    )
    db_session.expire_all()
    assert db_session.get(Order, order.id).status == "refund_pending"  # type: ignore[union-attr]
    assert (
        len(
            db_session.scalars(
                select(OrderPaymentDiscrepancy).where(
                    OrderPaymentDiscrepancy.order_id == order.id,
                    OrderPaymentDiscrepancy.reason == "refund_failed",
                )
            ).all()
        )
        == 1
    )

    # Поздний payment.refunded переводит в refunded, возвращает stock и создаёт 1 order.refunded
    assert (
        svc.apply_payment_event(
            make_payment_event(
                event_type="payment.refunded",
                order_id=order.id,
                amount_minor=3000,
                currency="EUR",
            )
        )
        == "refunded"
    )
    # Повтор payment.refunded идемпотентен
    assert (
        svc.apply_payment_event(
            make_payment_event(
                event_type="payment.refunded",
                order_id=order.id,
                amount_minor=3000,
                currency="EUR",
            )
        )
        == "already_refunded"
    )
    # Поздний payment.succeeded не ломает статус refunded
    assert (
        svc.apply_payment_event(
            make_payment_event(
                event_type="payment.succeeded",
                order_id=order.id,
                amount_minor=3000,
                currency="EUR",
            )
        )
        == "already_paid"
    )
    db_session.expire_all()
    assert db_session.get(Order, order.id).status == "refunded"  # type: ignore[union-attr]
    assert (
        len(
            db_session.scalars(
                select(OrderOutboxEvent).where(
                    OrderOutboxEvent.order_id == order.id,
                    OrderOutboxEvent.event_type == "order.refunded",
                )
            ).all()
        )
        == 1
    )
    assert (
        len(
            db_session.scalars(
                select(OrderOutboxEvent).where(
                    OrderOutboxEvent.order_id == order.id,
                    OrderOutboxEvent.event_type == "order.stock_release",
                )
            ).all()
        )
        == 1
    )


def test_concurrent_cancel_and_ship_race_only_one_wins(
    db_session: Session,
    session_factory: sessionmaker[Session],
) -> None:
    """Гонка отмены и отправки на одном оплаченном заказе: проходит строго ОДНА операция."""
    order, _s1_tok, _s2_tok, _buyer_tok, _admin_tok, sh1, _sh2 = (
        _create_paid_multi_seller_order(db_session)
    )
    with session_factory() as s:
        sh = s.get(Shipment, sh1)
        assert sh is not None
        seller_id = sh.seller_id
    buyer_id = order.user_id

    barrier = threading.Barrier(2)

    def _run_cancel() -> str:
        with session_factory() as s:
            svc = OrderService(
                order_repository=OrderRepository(s),
                catalog_client=shared_catalog_client,
                session=s,
            )
            barrier.wait()
            try:
                svc.cancel_order(order.id, buyer_id)
                return "cancelled"
            except OrderAlreadyShipped:
                return "blocked_shipped"

    def _run_ship() -> str:
        with session_factory() as s:
            svc = OrderService(
                order_repository=OrderRepository(s),
                catalog_client=shared_catalog_client,
                session=s,
            )
            barrier.wait()
            try:
                svc.ship_seller_shipment(sh1, seller_id)
                return "shipped"
            except OrderNotPaid:
                return "blocked_refund"

    with ThreadPoolExecutor(max_workers=2) as pool:
        f_cancel = pool.submit(_run_cancel)
        f_ship = pool.submit(_run_ship)
        outcomes = {f_cancel.result(), f_ship.result()}

    assert outcomes in (
        {"cancelled", "blocked_refund"},
        {"shipped", "blocked_shipped"},
    ), f"Both or neither won the race: {outcomes}"

    with session_factory() as s:
        refreshed_order = s.get(Order, order.id)
        refreshed_sh = s.get(Shipment, sh1)
        assert refreshed_order is not None and refreshed_sh is not None
        if outcomes == {"cancelled", "blocked_refund"}:
            assert refreshed_order.status == "refund_pending"
            assert refreshed_sh.status == "unshipped"
        else:
            assert refreshed_order.status == "paid"
            assert refreshed_sh.status == "shipped"
        assert refreshed_order.created_at <= datetime.datetime.now(
            datetime.UTC
        ) + datetime.timedelta(seconds=10)


@pytest.mark.parametrize("order_status", ["refund_pending", "refunded", "delivered"])
@pytest.mark.parametrize(
    "event_type", ["payment.failed", "payment.expired", "payment.processing"]
)
@pytest.mark.parametrize("expired_reserve", [False, True])
@pytest.mark.parametrize("use_matching_key", [True, False])
def test_late_payment_events_do_not_mutate_post_paid_orders(
    db_session: Session,
    order_status: str,
    event_type: str,
    expired_reserve: bool,
    use_matching_key: bool,
) -> None:
    """Поздние payment.failed/expired/processing не меняют ни статус, ни остатки, ни ключи попыток."""
    buyer, _ = _create_user_and_token(
        db_session, email=f"late_{uuid.uuid4().hex[:8]}@example.com"
    )
    product = _create_product(
        db_session, title="Late Event Item", price_minor=2000, stock=10
    )
    expires_at = datetime.datetime.now(datetime.UTC) + (
        datetime.timedelta(minutes=-10)
        if expired_reserve
        else datetime.timedelta(minutes=30)
    )
    order = _create_order(
        db_session,
        buyer.id,
        product,
        quantity=2,
        status=order_status,
    )
    order.expires_at = expires_at
    db_session.commit()
    stock_before = product.stock
    attempt_key_before = order.active_attempt_key
    seq_before = order.payment_attempt_seq
    reservations_before = dict(shared_catalog_client._reservations)

    svc = OrderService(
        order_repository=OrderRepository(db_session),
        catalog_client=shared_catalog_client,
        session=db_session,
    )
    event_key = (
        order.current_attempt_key
        if use_matching_key
        else f"order_{order.id}_attempt_stale"
    )
    outcome = svc.apply_payment_event(
        make_payment_event(
            event_type=event_type,
            order_id=order.id,
            attempt_key=event_key,
            amount_minor=order.total_minor,
            currency="EUR",
        )
    )
    assert outcome == "ignored"

    db_session.refresh(order)
    db_session.refresh(product)
    assert order.status == order_status
    assert order.active_attempt_key == attempt_key_before
    assert order.payment_attempt_seq == seq_before
    assert product.stock == stock_before
    assert shared_catalog_client._reservations == reservations_before
    outbox_rows = db_session.scalars(
        select(OrderOutboxEvent).where(OrderOutboxEvent.order_id == order.id)
    ).all()
    assert outbox_rows == []


@pytest.mark.parametrize("order_status", ["refund_pending", "refunded", "delivered"])
def test_reconcile_expired_orders_skips_post_paid_statuses_even_on_race(
    db_session: Session,
    order_status: str,
) -> None:
    """Сверка просроченных заказов не меняет refund_pending, refunded, delivered (в том числе при гонке фаз 1->3)."""
    buyer, _ = _create_user_and_token(
        db_session, email=f"rec_{uuid.uuid4().hex[:8]}@example.com"
    )
    product = _create_product(
        db_session, title="Reconcile Guard Item", price_minor=1800, stock=10
    )
    past = datetime.datetime.now(datetime.UTC) - datetime.timedelta(minutes=15)
    order = _create_order(
        db_session,
        buyer.id,
        product,
        quantity=2,
        status=order_status,
    )
    order.expires_at = past
    db_session.commit()
    stock_before = product.stock

    # 1) Прямая выборка не включает post-paid статусы
    payments_mock = MagicMock()
    svc = OrderService(
        order_repository=OrderRepository(db_session),
        catalog_client=shared_catalog_client,
        payments_client=payments_mock,
        session=db_session,
    )
    stats = svc.reconcile_expired_orders()
    assert stats["expired"] == 0
    assert payments_mock.cancel_order_payment.call_count == 0

    # 2) Симуляция гонки между фазой 1 (pending_payment) и фазой 3 (status стал post-paid)
    race_order = _create_order(
        db_session,
        buyer.id,
        product,
        quantity=1,
        status="pending_payment",
    )
    race_order.expires_at = past
    db_session.commit()
    race_stock_before = product.stock

    def _mutate_during_phase2(**_kwargs: object) -> None:
        o = db_session.get(Order, race_order.id)
        assert o is not None
        o.status = order_status
        db_session.commit()

    payments_mock.cancel_order_payment.side_effect = _mutate_during_phase2
    res = svc._reconcile_single_expired_order(
        race_order.id, datetime.datetime.now(datetime.UTC)
    )
    assert res == "skipped"

    db_session.refresh(order)
    db_session.refresh(race_order)
    db_session.refresh(product)
    assert order.status == order_status
    assert race_order.status == order_status
    assert product.stock == race_stock_before
    assert stock_before >= race_stock_before
    for oid in (order.id, race_order.id):
        outbox_rows = db_session.scalars(
            select(OrderOutboxEvent).where(OrderOutboxEvent.order_id == oid)
        ).all()
        assert outbox_rows == []


def test_refund_failed_after_succeeded_and_partial_refund_event_guards(
    db_session: Session,
) -> None:
    """payment.refund_failed после refunded фиксирует расхождение без повторных писем/списаний; частичный payment.refunded не закрывает заказ."""
    buyer, _ = _create_user_and_token(
        db_session, email=f"rfguard_{uuid.uuid4().hex[:8]}@example.com"
    )
    product = _create_product(
        db_session, title="Refund Guard Item", price_minor=3000, stock=10
    )
    order = _create_order(
        db_session,
        buyer.id,
        product,
        quantity=1,
        status="refund_pending",
    )
    catalog_mock = MagicMock()
    svc = OrderService(
        order_repository=OrderRepository(db_session),
        catalog_client=catalog_mock,
        session=db_session,
    )

    # Частичный payment.refunded не закрывает заказ и не возвращает остатки
    partial_ev = make_payment_event(
        event_type="payment.refunded",
        order_id=order.id,
        amount_minor=1500,
        currency="EUR",
    )
    assert svc.apply_payment_event(partial_ev) == "discrepancy"
    db_session.refresh(order)
    assert order.status == "refund_pending"
    assert catalog_mock.release_stock.call_count == 0
    assert (
        db_session.scalars(
            select(OrderPaymentDiscrepancy).where(
                OrderPaymentDiscrepancy.order_id == order.id,
                OrderPaymentDiscrepancy.reason == "refund_amount_mismatch",
            )
        ).first()
        is not None
    )

    # Полный payment.refunded закрывает заказ и создаёт ровно 1 order.refunded
    full_ev = make_payment_event(
        event_type="payment.refunded",
        order_id=order.id,
        amount_minor=3000,
        currency="EUR",
    )
    assert svc.apply_payment_event(full_ev) == "refunded"
    db_session.refresh(order)
    assert order.status == "refunded"
    assert catalog_mock.release_stock.call_count == 1

    # Поздний payment.refund_failed после succeeded -> расхождение, статус и остатки не меняются, 2-го письма нет
    failed_after_ev = make_payment_event(
        event_type="payment.refund_failed",
        order_id=order.id,
        amount_minor=3000,
        currency="EUR",
    )
    failed_after_ev.payload["failure_reason"] = "refund_failed_after_succeeded"
    assert svc.apply_payment_event(failed_after_ev) == "refund_failed"

    db_session.refresh(order)
    assert order.status == "refunded"
    assert catalog_mock.release_stock.call_count == 1
    refunded_outbox = db_session.scalars(
        select(OrderOutboxEvent).where(
            OrderOutboxEvent.order_id == order.id,
            OrderOutboxEvent.event_type == "order.refunded",
        )
    ).all()
    assert len(refunded_outbox) == 1
    assert (
        db_session.scalars(
            select(OrderPaymentDiscrepancy).where(
                OrderPaymentDiscrepancy.order_id == order.id,
                OrderPaymentDiscrepancy.reason == "refund_failed",
            )
        ).first()
        is not None
    )
