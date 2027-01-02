"""SQLAlchemy ORM модели за Catalog."""

import datetime

from sqlalchemy import (
    BigInteger,
    Boolean,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    SmallInteger,
    String,
    UniqueConstraint,
    func,
    text,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.db import Base


class Category(Base):
    """SQLAlchemy ORM модел за продуктови категории."""

    __tablename__ = "categories"
    __table_args__ = (
        Index(
            "uq_categories_name_lower",
            text("lower(trim(name))"),
            unique=True,
        ),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    name: Mapped[str] = mapped_column(String(255), nullable=False)


class Product(Base):
    """SQLAlchemy ORM модел за таблицата с продукти."""

    __tablename__ = "products"
    __table_args__ = (
        CheckConstraint(
            "price_minor >= 0", name="ck_products_price_minor_non_negative"
        ),
        CheckConstraint("stock >= 0", name="ck_products_stock_non_negative"),
        CheckConstraint("currency = 'EUR'", name="ck_products_currency_eur"),
        CheckConstraint(
            "favorites_count >= 0",
            name="ck_products_favorites_count_non_negative",
        ),
        CheckConstraint(
            "reviews_count >= 0",
            name="ck_products_reviews_count_non_negative",
        ),
        CheckConstraint(
            "rating_sum >= 0",
            name="ck_products_rating_sum_non_negative",
        ),
        Index(
            "ix_products_title_trgm",
            "title",
            postgresql_using="gin",
            postgresql_ops={"title": "gin_trgm_ops"},
        ),
        Index(
            "ix_products_description_trgm",
            "description",
            postgresql_using="gin",
            postgresql_ops={"description": "gin_trgm_ops"},
        ),
        Index("ix_products_price_minor", "price_minor"),
        Index("ix_products_created_at", "created_at"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    seller_id: Mapped[int] = mapped_column(
        Integer,
        nullable=False,
        index=True,
    )
    category_id: Mapped[int | None] = mapped_column(
        Integer,
        ForeignKey("categories.id", ondelete="RESTRICT"),
        nullable=True,
        index=True,
        default=None,
    )
    title: Mapped[str] = mapped_column(String(255), nullable=False)
    description: Mapped[str | None] = mapped_column(
        String(2000), nullable=True, default=None
    )
    image_url: Mapped[str | None] = mapped_column(
        String(2048), nullable=True, default=None
    )
    price_minor: Mapped[int] = mapped_column(Integer, nullable=False)
    currency: Mapped[str] = mapped_column(String(3), nullable=False, default="EUR")
    stock: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    created_at: Mapped[datetime.datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
        default=lambda: datetime.datetime.now(datetime.UTC),
    )
    archived_at: Mapped[datetime.datetime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
        default=None,
        index=True,
    )
    favorites_count: Mapped[int] = mapped_column(
        Integer,
        nullable=False,
        default=0,
        server_default="0",
    )
    reviews_count: Mapped[int] = mapped_column(
        Integer,
        nullable=False,
        default=0,
        server_default="0",
    )
    rating_sum: Mapped[int] = mapped_column(
        Integer,
        nullable=False,
        default=0,
        server_default="0",
    )

    @property
    def is_archived(self) -> bool:
        """Проверява дали продуктът е архивиран."""
        return self.archived_at is not None

    @property
    def rating_average(self) -> float | None:
        """Връща средната оценка за продукта или None, ако няма отзиви."""
        if self.reviews_count <= 0:
            return None
        return round(self.rating_sum / self.reviews_count, 2)


class ProductFavorite(Base):
    """SQLAlchemy ORM модел за таблицата с избранни продукти."""

    __tablename__ = "product_favorites"
    __table_args__ = (
        Index(
            "ix_product_favorites_user_created",
            "user_id",
            text("created_at DESC"),
            text("product_id DESC"),
        ),
        Index("ix_product_favorites_product_id", "product_id"),
    )

    user_id: Mapped[int] = mapped_column(Integer, primary_key=True)
    product_id: Mapped[int] = mapped_column(
        Integer,
        ForeignKey("products.id", ondelete="CASCADE"),
        primary_key=True,
    )
    created_at: Mapped[datetime.datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
        default=lambda: datetime.datetime.now(datetime.UTC),
    )


class ProductReview(Base):
    """SQLAlchemy ORM модел за таблицата с отзиви за продукти."""

    __tablename__ = "product_reviews"
    __table_args__ = (
        UniqueConstraint(
            "product_id",
            "user_id",
            name="uq_product_reviews_product_id_user_id",
        ),
        CheckConstraint(
            "rating >= 1 AND rating <= 5",
            name="ck_product_reviews_rating_range",
        ),
        Index(
            "ix_product_reviews_product_created",
            "product_id",
            text("created_at DESC"),
            text("id DESC"),
        ),
        Index("ix_product_reviews_user_id", "user_id"),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    product_id: Mapped[int] = mapped_column(
        Integer,
        ForeignKey("products.id", ondelete="CASCADE"),
        nullable=False,
    )
    user_id: Mapped[int] = mapped_column(Integer, nullable=False)
    rating: Mapped[int] = mapped_column(SmallInteger, nullable=False)
    comment: Mapped[str | None] = mapped_column(
        String(1000), nullable=True, default=None
    )
    created_at: Mapped[datetime.datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
        default=lambda: datetime.datetime.now(datetime.UTC),
    )
    updated_at: Mapped[datetime.datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
        default=lambda: datetime.datetime.now(datetime.UTC),
    )


class SellerStatus(Base):
    """SQLAlchemy ORM модел за локална видимост на статус на продавач в каталога."""

    __tablename__ = "seller_statuses"

    seller_id: Mapped[int] = mapped_column(
        Integer, primary_key=True, autoincrement=False
    )
    status: Mapped[str] = mapped_column(String(32), nullable=False, default="active")
    updated_at: Mapped[datetime.datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        default=lambda: datetime.datetime.now(datetime.UTC),
    )


class SellerInboxEvent(Base):
    """SQLAlchemy ORM модел за приети събития за статус на продавачи."""

    __tablename__ = "seller_inbox_events"

    event_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    seller_id: Mapped[int] = mapped_column(Integer, nullable=False, index=True)
    event_type: Mapped[str] = mapped_column(String(64), nullable=False)
    status: Mapped[str] = mapped_column(String(32), nullable=False)
    received_at: Mapped[datetime.datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        default=lambda: datetime.datetime.now(datetime.UTC),
    )


class StockReservation(Base):
    """SQLAlchemy ORM модел за резервации на складова наличност от поръчки."""

    __tablename__ = "stock_reservations"
    __table_args__ = (
        UniqueConstraint(
            "order_id",
            "product_id",
            name="uq_stock_reservations_order_id_product_id",
        ),
        CheckConstraint("quantity > 0", name="ck_stock_reservations_qty_positive"),
        CheckConstraint(
            "status IN ('reserved', 'released')",
            name="ck_stock_reservations_status_valid",
        ),
        Index("ix_stock_reservations_order_id", "order_id"),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    order_id: Mapped[int] = mapped_column(BigInteger, nullable=False)
    product_id: Mapped[int] = mapped_column(
        Integer,
        ForeignKey("products.id", ondelete="RESTRICT"),
        nullable=False,
    )
    quantity: Mapped[int] = mapped_column(Integer, nullable=False)
    status: Mapped[str] = mapped_column(String(32), nullable=False, default="reserved")
    created_at: Mapped[datetime.datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        default=lambda: datetime.datetime.now(datetime.UTC),
    )
    updated_at: Mapped[datetime.datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        default=lambda: datetime.datetime.now(datetime.UTC),
    )


class OrderStockRelease(Base):
    """SQLAlchemy ORM модел за регистрирани освобождавания на складови наличности по поръчки."""

    __tablename__ = "order_stock_releases"

    order_id: Mapped[int] = mapped_column(
        BigInteger, primary_key=True, autoincrement=False
    )
    released_at: Mapped[datetime.datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        default=lambda: datetime.datetime.now(datetime.UTC),
    )
