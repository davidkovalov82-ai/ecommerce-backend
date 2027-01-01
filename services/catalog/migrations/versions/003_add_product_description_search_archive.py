"""add product description, created_at, archived_at, and pg_trgm search indexes

Revision ID: 003_catalog_desc_search_arch
Revises: 002_catalog_order_releases
Create Date: 2027-01-01 18:00:00.000000

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "003_catalog_desc_search_arch"
down_revision: str | Sequence[str] | None = "002_catalog_order_releases"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Добавя описание, дата на създаване, архивиране и pg_trgm индекси за търсене."""
    op.execute("CREATE EXTENSION IF NOT EXISTS pg_trgm")
    op.add_column(
        "products",
        sa.Column("description", sa.String(length=2000), nullable=True),
    )
    op.add_column(
        "products",
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
    )
    op.add_column(
        "products",
        sa.Column("archived_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.create_index(
        "ix_products_archived_at",
        "products",
        ["archived_at"],
        unique=False,
    )
    op.create_index(
        "ix_products_price_minor",
        "products",
        ["price_minor"],
        unique=False,
    )
    op.create_index(
        "ix_products_created_at",
        "products",
        ["created_at"],
        unique=False,
    )
    op.create_index(
        "ix_products_title_trgm",
        "products",
        ["title"],
        unique=False,
        postgresql_using="gin",
        postgresql_ops={"title": "gin_trgm_ops"},
    )
    op.create_index(
        "ix_products_description_trgm",
        "products",
        ["description"],
        unique=False,
        postgresql_using="gin",
        postgresql_ops={"description": "gin_trgm_ops"},
    )


def downgrade() -> None:
    """Премахва индексите и колоните за описание, дата на създаване и архивиране."""
    op.drop_index("ix_products_description_trgm", table_name="products")
    op.drop_index("ix_products_title_trgm", table_name="products")
    op.drop_index("ix_products_created_at", table_name="products")
    op.drop_index("ix_products_price_minor", table_name="products")
    op.drop_index("ix_products_archived_at", table_name="products")
    op.drop_column("products", "archived_at")
    op.drop_column("products", "created_at")
    op.drop_column("products", "description")
    op.execute(
        """
        DO $$
        BEGIN
            IF EXISTS (
                SELECT 1
                FROM pg_extension e
                JOIN pg_roles r ON r.oid = e.extowner
                WHERE e.extname = 'pg_trgm' AND r.rolname = current_user
            ) THEN
                DROP EXTENSION pg_trgm;
            END IF;
        END $$;
        """
    )
