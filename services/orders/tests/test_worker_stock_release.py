"""Тестове за освобождаване на складовия резерв от orders воркерите."""

import datetime
from unittest.mock import MagicMock

from sqlalchemy.orm import Session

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


class _NonClosingSession:
    """Контекстна обвивка около споделената тестова сесия без преждевременно close()."""

    def __init__(self, session: Session) -> None:
        self._session = session

    def __enter__(self) -> Session:
        return self._session

    def __exit__(self, *_args: object) -> None:
        pass
