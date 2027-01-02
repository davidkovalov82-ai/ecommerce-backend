"""add product favorites, reviews, and denormalized counters

Revision ID: 005_catalog_favorites_reviews
Revises: 004_catalog_product_image_url
Create Date: 2027-01-02 19:30:00.000000

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "005_catalog_favorites_reviews"
down_revision: str | Sequence[str] | None = "004_catalog_product_image_url"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Добавя броячи към products и таблици product_favorites и product_reviews."""
    op.add_column(
        "products",
        sa.Column(
            "favorites_count",
            sa.Integer(),
            nullable=False,
            server_default="0",
        ),
    )
    op.add_column(
        "products",
        sa.Column(
            "reviews_count",
            sa.Integer(),
            nullable=False,
            server_default="0",
        ),
    )
    op.add_column(
        "products",
        sa.Column(
            "rating_sum",
            sa.Integer(),
            nullable=False,
            server_default="0",
        ),
    )
    op.create_check_constraint(
        "ck_products_favorites_count_non_negative",
        "products",
        "favorites_count >= 0",
    )
    op.create_check_constraint(
        "ck_products_reviews_count_non_negative",
        "products",
        "reviews_count >= 0",
    )
    op.create_check_constraint(
        "ck_products_rating_sum_non_negative",
        "products",
        "rating_sum >= 0",
    )

    op.create_table(
        "product_favorites",
        sa.Column("user_id", sa.Integer(), nullable=False),
        sa.Column("product_id", sa.Integer(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.func.now(),
        ),
        sa.ForeignKeyConstraint(
            ["product_id"],
            ["products.id"],
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("user_id", "product_id"),
    )
    op.create_index(
        "ix_product_favorites_user_created",
        "product_favorites",
        ["user_id", sa.text("created_at DESC"), sa.text("product_id DESC")],
    )
    op.create_index(
        "ix_product_favorites_product_id",
        "product_favorites",
        ["product_id"],
    )

    op.create_table(
        "product_reviews",
        sa.Column("id", sa.BigInteger(), autoincrement=True, nullable=False),
        sa.Column("product_id", sa.Integer(), nullable=False),
        sa.Column("user_id", sa.Integer(), nullable=False),
        sa.Column("rating", sa.SmallInteger(), nullable=False),
        sa.Column("comment", sa.String(length=1000), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.func.now(),
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.func.now(),
        ),
        sa.CheckConstraint(
            "rating >= 1 AND rating <= 5",
            name="ck_product_reviews_rating_range",
        ),
        sa.ForeignKeyConstraint(
            ["product_id"],
            ["products.id"],
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "product_id",
            "user_id",
            name="uq_product_reviews_product_id_user_id",
        ),
    )
    op.create_index(
        "ix_product_reviews_product_created",
        "product_reviews",
        ["product_id", sa.text("created_at DESC"), sa.text("id DESC")],
    )
    op.create_index(
        "ix_product_reviews_user_id",
        "product_reviews",
        ["user_id"],
    )


def downgrade() -> None:
    """Премахва product_reviews, product_favorites и броячите от products."""
    op.drop_index("ix_product_reviews_user_id", table_name="product_reviews")
    op.drop_index("ix_product_reviews_product_created", table_name="product_reviews")
    op.drop_table("product_reviews")

    op.drop_index("ix_product_favorites_product_id", table_name="product_favorites")
    op.drop_index("ix_product_favorites_user_created", table_name="product_favorites")
    op.drop_table("product_favorites")

    op.drop_constraint(
        "ck_products_rating_sum_non_negative",
        "products",
        type_="check",
    )
    op.drop_constraint(
        "ck_products_reviews_count_non_negative",
        "products",
        type_="check",
    )
    op.drop_constraint(
        "ck_products_favorites_count_non_negative",
        "products",
        type_="check",
    )
    op.drop_column("products", "rating_sum")
    op.drop_column("products", "reviews_count")
    op.drop_column("products", "favorites_count")
