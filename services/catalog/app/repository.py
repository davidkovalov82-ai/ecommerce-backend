"""Хранилища за достъп до данни в Catalog."""

import datetime
from collections.abc import Sequence

from sqlalchemy import func, or_, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from app.models import (
    Category,
    OrderStockRelease,
    Product,
    ProductFavorite,
    ProductReview,
    SellerInboxEvent,
    SellerStatus,
    StockReservation,
)
from app.schemas import ArchivedFilter, ProductSort


def escape_like_pattern(value: str) -> str:
    """Екранира специалните символи за LIKE/ILIKE (\\, %, _)."""
    return value.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


class CategoryRepository:
    """Хранилище за продуктови категории."""

    def __init__(self, session: Session) -> None:
        self._session = session

    def get_by_id(self, category_id: int) -> Category | None:
        """Извлича категория по ID."""
        return self._session.get(Category, category_id)

    def get_by_name(self, name: str) -> Category | None:
        """Извлича категория по нормализирано име."""
        stmt = select(Category).where(
            func.lower(func.trim(Category.name)) == func.lower(func.trim(name))
        )
        return self._session.scalars(stmt).first()

    def list_all(self) -> Sequence[Category]:
        """Извлича всички категории със стабилна сортировка по ID възходящо."""
        stmt = select(Category).order_by(Category.id.asc())
        return self._session.scalars(stmt).all()

    def create(self, category: Category) -> Category:
        """Добавя категория в текущата сесия и прави flush."""
        self._session.add(category)
        self._session.flush()
        return category

    def delete(self, category: Category) -> None:
        """Изтрива категория от текущата сесия и прави flush."""
        self._session.delete(category)
        self._session.flush()


class ProductRepository:
    """Хранилище за продукти."""

    def __init__(self, session: Session) -> None:
        self._session = session

    def get_by_id(self, product_id: int) -> Product | None:
        """Извлича продукт по неговото ID."""
        return self._session.get(Product, product_id)

    def get_by_id_for_update(self, product_id: int) -> Product | None:
        """Извлича и заключва продукт по ID за атомарна промяна на броячи."""
        stmt = (
            select(Product)
            .where(Product.id == product_id)
            .with_for_update()
            .execution_options(populate_existing=True)
        )
        return self._session.scalars(stmt).one_or_none()

    def get_active_by_id_for_update(self, product_id: int) -> Product | None:
        """Извлича и заключва активен продукт по ID, отчитайки статуса на продавача."""
        stmt = (
            select(Product)
            .outerjoin(SellerStatus, Product.seller_id == SellerStatus.seller_id)
            .where(
                Product.id == product_id,
                Product.active.is_(True),
                Product.archived_at.is_(None),
                or_(
                    SellerStatus.seller_id.is_(None),
                    SellerStatus.status == "active",
                ),
            )
            .with_for_update(of=Product)
            .execution_options(populate_existing=True)
        )
        return self._session.scalars(stmt).one_or_none()

    def get_active_by_id(self, product_id: int) -> Product | None:
        """Извлича активен и неархивиран продукт по ID, отчитайки статуса на продавача."""
        stmt = (
            select(Product)
            .outerjoin(SellerStatus, Product.seller_id == SellerStatus.seller_id)
            .where(
                Product.id == product_id,
                Product.active.is_(True),
                Product.archived_at.is_(None),
                or_(
                    SellerStatus.seller_id.is_(None),
                    SellerStatus.status == "active",
                ),
            )
        )
        return self._session.scalars(stmt).one_or_none()

    def get_by_ids(self, product_ids: Sequence[int]) -> Sequence[Product]:
        """Извлича списък с продукти по IDs."""
        if not product_ids:
            return []
        stmt = select(Product).where(Product.id.in_(product_ids))
        return self._session.scalars(stmt).all()

    def get_by_ids_for_update(self, product_ids: Sequence[int]) -> Sequence[Product]:
        """Извлича и заключва продукти за промяна, сортирани по ID възходящо."""
        if not product_ids:
            return []
        sorted_ids = sorted(set(product_ids))
        stmt = (
            select(Product)
            .where(Product.id.in_(sorted_ids))
            .order_by(Product.id.asc())
            .with_for_update()
            .execution_options(populate_existing=True)
        )
        return self._session.scalars(stmt).all()

    def list_active(
        self,
        limit: int,
        offset: int,
        category_id: int | None = None,
        q: str | None = None,
        price_min: int | None = None,
        price_max: int | None = None,
        sort: ProductSort | None = None,
    ) -> Sequence[Product]:
        """Извлича списък с активни и неархивирани продукти с търсене, филтри и стабилна сортировка."""
        stmt = (
            select(Product)
            .outerjoin(SellerStatus, Product.seller_id == SellerStatus.seller_id)
            .where(
                Product.active.is_(True),
                Product.archived_at.is_(None),
                or_(
                    SellerStatus.seller_id.is_(None),
                    SellerStatus.status == "active",
                ),
            )
        )
        if category_id is not None:
            stmt = stmt.where(Product.category_id == category_id)
        if q is not None:
            query_text = q.strip()
            if query_text:
                pattern = f"%{escape_like_pattern(query_text)}%"
                stmt = stmt.where(
                    or_(
                        Product.title.ilike(pattern, escape="\\"),
                        Product.description.ilike(pattern, escape="\\"),
                    )
                )
        if price_min is not None:
            stmt = stmt.where(Product.price_minor >= price_min)
        if price_max is not None:
            stmt = stmt.where(Product.price_minor <= price_max)

        if sort == "newest":
            stmt = stmt.order_by(Product.created_at.desc(), Product.id.desc())
        elif sort == "price_asc":
            stmt = stmt.order_by(Product.price_minor.asc(), Product.id.asc())
        elif sort == "price_desc":
            stmt = stmt.order_by(Product.price_minor.desc(), Product.id.asc())
        else:
            stmt = stmt.order_by(Product.id.asc())

        stmt = stmt.limit(limit).offset(offset)
        return self._session.scalars(stmt).all()

    def has_products_in_category(self, category_id: int) -> bool:
        """Проверява дали в дадена категория съществува поне един продукт."""
        stmt = select(Product.id).where(Product.category_id == category_id).limit(1)
        return self._session.scalars(stmt).first() is not None

    def list_by_seller(
        self,
        seller_id: int,
        limit: int,
        offset: int,
        archived: ArchivedFilter = "false",
    ) -> Sequence[Product]:
        """Извлича продукти на конкретен продавач (с филтър за архивирани)."""
        stmt = select(Product).where(Product.seller_id == seller_id)
        if archived == "false":
            stmt = stmt.where(Product.archived_at.is_(None))
        elif archived == "true":
            stmt = stmt.where(Product.archived_at.is_not(None))
        stmt = stmt.order_by(Product.id.asc()).limit(limit).offset(offset)
        return self._session.scalars(stmt).all()

    def create(self, product: Product) -> Product:
        """Добавя продукт в текущата сесия и прави flush."""
        self._session.add(product)
        self._session.flush()
        return product


class SellerStatusRepository:
    """Хранилище за локалния статус на продавачи в Catalog."""

    def __init__(self, session: Session) -> None:
        self._session = session

    def get_by_id(self, seller_id: int) -> SellerStatus | None:
        """Извлича статус на продавач по ID."""
        return self._session.get(SellerStatus, seller_id)

    def get_by_ids(self, seller_ids: Sequence[int]) -> dict[int, str]:
        """Извлича речник {seller_id: status} за подадените ID-та."""
        if not seller_ids:
            return {}
        stmt = select(SellerStatus).where(SellerStatus.seller_id.in_(set(seller_ids)))
        rows = self._session.scalars(stmt).all()
        return {r.seller_id: r.status for r in rows}

    def upsert_status(
        self,
        seller_id: int,
        status: str,
        updated_at: datetime.datetime | None = None,
    ) -> bool:
        """Вмъква или обновява локалния статус на продавач със защита от по-стари събития."""
        now = updated_at or datetime.datetime.now(datetime.UTC)
        stmt = (
            insert(SellerStatus)
            .values(seller_id=seller_id, status=status, updated_at=now)
            .on_conflict_do_update(
                index_elements=[SellerStatus.seller_id],
                set_={"status": status, "updated_at": now},
                where=(SellerStatus.updated_at <= now),
            )
            .returning(SellerStatus.seller_id)
        )
        res = self._session.execute(stmt).scalar_one_or_none()
        self._session.flush()
        return res is not None

    def is_inbox_event_processed(self, event_id: str) -> bool:
        """Проверява дали дадено събитие вече е обработено."""
        stmt = (
            select(SellerInboxEvent.event_id)
            .where(SellerInboxEvent.event_id == event_id)
            .limit(1)
        )
        return self._session.scalars(stmt).first() is not None

    def record_inbox_event_idempotent(
        self,
        event_id: str,
        seller_id: int,
        event_type: str,
        status: str,
    ) -> bool:
        """Записва събитие в inbox таблицата идемпотентно."""
        stmt = (
            insert(SellerInboxEvent)
            .values(
                event_id=event_id,
                seller_id=seller_id,
                event_type=event_type,
                status=status,
                received_at=datetime.datetime.now(datetime.UTC),
            )
            .on_conflict_do_nothing(index_elements=[SellerInboxEvent.event_id])
            .returning(SellerInboxEvent.event_id)
        )
        res = self._session.execute(stmt).scalar_one_or_none()
        self._session.flush()
        return res is not None


class ReservationRepository:
    """Хранилище за резервации на складови наличности."""

    def __init__(self, session: Session) -> None:
        self._session = session

    def get_by_order_id(self, order_id: int) -> Sequence[StockReservation]:
        """Извлича всички резервации за дадена поръчка."""
        stmt = (
            select(StockReservation)
            .where(StockReservation.order_id == order_id)
            .order_by(StockReservation.product_id.asc())
        )
        return self._session.scalars(stmt).all()

    def get_by_order_id_for_update(self, order_id: int) -> Sequence[StockReservation]:
        """Извлича и заключва резервациите за поръчка."""
        stmt = (
            select(StockReservation)
            .where(StockReservation.order_id == order_id)
            .order_by(StockReservation.product_id.asc())
            .with_for_update()
        )
        return self._session.scalars(stmt).all()

    def create(self, reservation: StockReservation) -> StockReservation:
        """Добавя запис за резервация."""
        self._session.add(reservation)
        self._session.flush()
        return reservation

    def is_order_released(self, order_id: int) -> bool:
        """Проверява дали за поръчката вече е записан терминален факт за освобождаване."""
        stmt = select(OrderStockRelease).where(OrderStockRelease.order_id == order_id)
        return self._session.scalar(stmt) is not None

    def mark_order_released(self, order_id: int) -> None:
        """Записва терминалния факт за освобождаване на складова наличност."""
        stmt = (
            insert(OrderStockRelease)
            .values(
                order_id=order_id,
                released_at=datetime.datetime.now(datetime.UTC),
            )
            .on_conflict_do_nothing(index_elements=[OrderStockRelease.order_id])
        )
        self._session.execute(stmt)
        self._session.flush()


class FavoriteRepository:
    """Хранилище за избранни продукти."""

    def __init__(self, session: Session) -> None:
        self._session = session

    def add_idempotent(
        self,
        user_id: int,
        product_id: int,
        created_at: datetime.datetime | None = None,
    ) -> bool:
        """Добавя продукт в любими идемпотентно; връща True само при нов запис."""
        now = created_at or datetime.datetime.now(datetime.UTC)
        stmt = (
            insert(ProductFavorite)
            .values(user_id=user_id, product_id=product_id, created_at=now)
            .on_conflict_do_nothing(
                index_elements=[ProductFavorite.user_id, ProductFavorite.product_id]
            )
            .returning(ProductFavorite.product_id)
        )
        inserted = self._session.execute(stmt).scalar_one_or_none()
        self._session.flush()
        return inserted is not None

    def remove_idempotent(self, user_id: int, product_id: int) -> bool:
        """Премахва продукт от любими идемпотентно; връща True само при реално изтриване."""
        row = self._session.get(ProductFavorite, (user_id, product_id))
        if row is None:
            return False
        self._session.delete(row)
        self._session.flush()
        return True

    def list_active_product_ids(self, user_id: int) -> list[int]:
        """Връща ID-тата на активните, неархивирани любими продукти на потребителя."""
        stmt = (
            select(ProductFavorite.product_id)
            .join(Product, ProductFavorite.product_id == Product.id)
            .outerjoin(SellerStatus, Product.seller_id == SellerStatus.seller_id)
            .where(
                ProductFavorite.user_id == user_id,
                Product.active.is_(True),
                Product.archived_at.is_(None),
                or_(
                    SellerStatus.seller_id.is_(None),
                    SellerStatus.status == "active",
                ),
            )
            .order_by(
                ProductFavorite.created_at.desc(),
                ProductFavorite.product_id.desc(),
            )
        )
        return list(self._session.scalars(stmt).all())

    def list_active_products(
        self,
        user_id: int,
        limit: int,
        offset: int,
    ) -> tuple[Sequence[Product], int]:
        """Връща страница с активни любими продукти и общия им брой."""
        active_filter = (
            ProductFavorite.user_id == user_id,
            Product.active.is_(True),
            Product.archived_at.is_(None),
            or_(
                SellerStatus.seller_id.is_(None),
                SellerStatus.status == "active",
            ),
        )
        count_stmt = (
            select(func.count(ProductFavorite.product_id))
            .join(Product, ProductFavorite.product_id == Product.id)
            .outerjoin(SellerStatus, Product.seller_id == SellerStatus.seller_id)
            .where(*active_filter)
        )
        total = int(self._session.scalar(count_stmt) or 0)

        stmt = (
            select(Product)
            .join(ProductFavorite, ProductFavorite.product_id == Product.id)
            .outerjoin(SellerStatus, Product.seller_id == SellerStatus.seller_id)
            .where(*active_filter)
            .order_by(
                ProductFavorite.created_at.desc(),
                ProductFavorite.product_id.desc(),
            )
            .limit(limit)
            .offset(offset)
        )
        items = self._session.scalars(stmt).all()
        return items, total


class ReviewRepository:
    """Хранилище за отзиви за продукти."""

    def __init__(self, session: Session) -> None:
        self._session = session

    def get_by_id_and_product(
        self,
        review_id: int,
        product_id: int,
    ) -> ProductReview | None:
        """Извлича отзив по неговото ID и ID на продукта."""
        stmt = select(ProductReview).where(
            ProductReview.id == review_id,
            ProductReview.product_id == product_id,
        )
        return self._session.scalars(stmt).one_or_none()

    def get_by_product_and_user(
        self,
        product_id: int,
        user_id: int,
    ) -> ProductReview | None:
        """Извлича отзива на конкретен потребител за даден продукт."""
        stmt = select(ProductReview).where(
            ProductReview.product_id == product_id,
            ProductReview.user_id == user_id,
        )
        return self._session.scalars(stmt).one_or_none()

    def list_by_product(
        self,
        product_id: int,
        limit: int,
        offset: int,
    ) -> Sequence[ProductReview]:
        """Връща отзивите за продукт (най-новите първо)."""
        stmt = (
            select(ProductReview)
            .where(ProductReview.product_id == product_id)
            .order_by(ProductReview.created_at.desc(), ProductReview.id.desc())
            .limit(limit)
            .offset(offset)
        )
        return self._session.scalars(stmt).all()

    def get_rating_counts(self, product_id: int) -> dict[str, int]:
        """Връща броя отзиви за всяка оценка от 1 до 5."""
        stmt = (
            select(ProductReview.rating, func.count(ProductReview.id))
            .where(ProductReview.product_id == product_id)
            .group_by(ProductReview.rating)
        )
        counts = {"5": 0, "4": 0, "3": 0, "2": 0, "1": 0}
        for rating, cnt in self._session.execute(stmt).all():
            counts[str(rating)] = int(cnt)
        return counts

    def create(self, review: ProductReview) -> ProductReview:
        """Добавя отзив в текущата сесия и прави flush."""
        self._session.add(review)
        self._session.flush()
        return review

    def delete(self, review: ProductReview) -> None:
        """Изтрива отзив от текущата сесия и прави flush."""
        self._session.delete(review)
        self._session.flush()
