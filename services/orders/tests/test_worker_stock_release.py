"""Тестове за освобождаване на складовия резерв от orders воркерите."""

import datetime
from unittest.mock import MagicMock

import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.modules.orders.models import OrderOutboxEvent
from app.modules.orders.outbox_processor import OutboxProcessor
from app.modules.orders.repository import OrderRepository
from app.modules.orders.service import OrderService
from tests.orders.helpers import _create_order, _create_product, _create_user_and_token
from tests.payments.helpers import make_payment_event


def test_payment_cancelled_releases_stock_without_cart_client(
    db_session: Session,
) -> None:
    """payment.cancelled освобождава резерва през CatalogClient без нужда от CartClient."""
    user, _ = _create_user_and_token(db_session, email="cancel-worker@example.com")
    product = _create_product(
        db_session, title="Item Cancel", price_minor=1500, stock=10
    )
    order = _create_order(db_session, user.id, product, quantity=2)

    catalog_client = MagicMock()
    service = OrderService(
        order_repository=OrderRepository(db_session),
        catalog_client=catalog_client,
        session=db_session,
    )
    assert service._cart_client_instance is None
    assert service._payments_client_instance is None
    assert service._users_client_instance is None

    event = make_payment_event(
        event_type="payment.cancelled",
        order_id=order.id,
        payment_attempt_id=None,
    )
    outcome = service.apply_payment_event(event)
    assert outcome == "cancelled"

    catalog_client.release_stock.assert_called_once_with(order.id)
    assert service._cart_client_instance is None
    assert service._payments_client_instance is None
    assert service._users_client_instance is None


def test_payment_failed_on_expired_order_releases_stock_and_outbox_retries(
    db_session: Session,
) -> None:
    """При payment.failed за изтекла поръчка се създава order.stock_release и outbox го доставя."""
    user, _ = _create_user_and_token(db_session, email="expire-worker@example.com")
    product = _create_product(
        db_session, title="Item Expire", price_minor=2000, stock=5
    )
    past = datetime.datetime.now(datetime.UTC) - datetime.timedelta(minutes=10)
    order = _create_order(db_session, user.id, product, quantity=1)
    order.expires_at = past
    db_session.commit()

    # Незабавното освобождаване временно пада -> остава pending за outbox
    failing_catalog = MagicMock()
    failing_catalog.release_stock.side_effect = RuntimeError("catalog unavailable")
    service = OrderService(
        order_repository=OrderRepository(db_session),
        catalog_client=failing_catalog,
        session=db_session,
    )

    event = make_payment_event(
        event_type="payment.failed",
        order_id=order.id,
        amount_minor=order.total_minor,
    )
    outcome = service.apply_payment_event(event)
    assert outcome == "expired"
    failing_catalog.release_stock.assert_called_once_with(order.id)

    repo = OrderRepository(db_session)
    outbox_ev = repo.get_outbox_event(order.id, "order.stock_release")
    assert outbox_ev is not None
    assert outbox_ev.status == "pending"

    # OutboxProcessor успешно довършва освобождаването към Catalog
    healthy_catalog = MagicMock()
    publisher = MagicMock()
    processor = OutboxProcessor(
        session_factory=lambda: _NonClosingSession(db_session),
        publisher=publisher,
        catalog_client=healthy_catalog,
    )
    stats = processor.process_pending_events(limit=10)
    assert stats["published"] >= 1
    assert stats["failed"] == 0
    healthy_catalog.release_stock.assert_called_once_with(order_id=order.id)

    db_session.refresh(outbox_ev)
    assert outbox_ev.status == "published"


def test_payment_cancelled_crash_before_immediate_release_releases_stock_once_via_outbox(
    db_session: Session,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """При сбое после commit статуса cancelled (до _publish_stock_release_immediate) outbox снимает резерв ровно один раз."""
    user, _ = _create_user_and_token(db_session, email="crash-cancel@example.com")
    product = _create_product(
        db_session, title="Item Crash Cancel", price_minor=1800, stock=8
    )
    order = _create_order(db_session, user.id, product, quantity=3)

    catalog_client = MagicMock()
    service = OrderService(
        order_repository=OrderRepository(db_session),
        catalog_client=catalog_client,
        session=db_session,
    )

    def _crash(_order_id: int) -> None:
        raise RuntimeError("simulated crash after commit")

    monkeypatch.setattr(service, "_publish_stock_release_immediate", _crash)

    event = make_payment_event(
        event_type="payment.cancelled",
        order_id=order.id,
        payment_attempt_id=None,
    )
    with pytest.raises(RuntimeError, match="simulated crash after commit"):
        service.apply_payment_event(event)

    db_session.refresh(order)
    assert order.status == "cancelled"
    catalog_client.release_stock.assert_not_called()

    rows = (
        db_session.execute(
            select(OrderOutboxEvent).where(
                OrderOutboxEvent.order_id == order.id,
                OrderOutboxEvent.event_type == "order.stock_release",
            )
        )
        .scalars()
        .all()
    )
    assert len(rows) == 1
    outbox_ev = rows[0]
    assert outbox_ev.status == "pending"
    assert outbox_ev.payload == {"order_id": order.id}

    # Повторная доставка того же payment.cancelled из RabbitMQ не создаёт дубль и не вызывает Catalog повторно
    redelivery_catalog = MagicMock()
    redelivery_service = OrderService(
        order_repository=OrderRepository(db_session),
        catalog_client=redelivery_catalog,
        session=db_session,
    )
    assert redelivery_service.apply_payment_event(event) == "already_processed"
    redelivery_catalog.release_stock.assert_not_called()

    rows_after_redelivery = (
        db_session.execute(
            select(OrderOutboxEvent).where(
                OrderOutboxEvent.order_id == order.id,
                OrderOutboxEvent.event_type == "order.stock_release",
            )
        )
        .scalars()
        .all()
    )
    assert len(rows_after_redelivery) == 1

    # OutboxProcessor гарантированно снимает резерв ровно один раз
    outbox_catalog = MagicMock()
    publisher = MagicMock()
    processor = OutboxProcessor(
        session_factory=lambda: _NonClosingSession(db_session),
        publisher=publisher,
        catalog_client=outbox_catalog,
    )
    stats = processor.process_pending_events(limit=10)
    assert stats["published"] == 2
    assert stats["failed"] == 0
    outbox_catalog.release_stock.assert_called_once_with(order_id=order.id)
    assert publisher.publish_event.call_count == 1
    assert publisher.publish_event.call_args.kwargs["routing_key"] == "order.cancelled"

    db_session.refresh(outbox_ev)
    assert outbox_ev.status == "published"

    # Повторный запуск outbox-воркера ничего не вызывает повторно
    stats_repeat = processor.process_pending_events(limit=10)
    assert stats_repeat["processed"] == 0
    assert stats_repeat["published"] == 0
    assert outbox_catalog.release_stock.call_count == 1


class _NonClosingSession:
    """Контекстна обвивка около споделената тестова сесия без преждевременно close()."""

    def __init__(self, session: Session) -> None:
        self._session = session

    def __enter__(self) -> Session:
        return self._session

    def __exit__(self, *_args: object) -> None:
        pass
