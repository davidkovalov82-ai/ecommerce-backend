"""add product image_url column

Revision ID: 004_catalog_product_image_url
Revises: 003_catalog_desc_search_arch
Create Date: 2027-01-01 21:00:00.000000

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "004_catalog_product_image_url"
down_revision: str | Sequence[str] | None = "003_catalog_desc_search_arch"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Добавя незадължителна колона image_url към таблицата products."""
    op.add_column(
        "products",
        sa.Column("image_url", sa.String(length=2048), nullable=True),
    )


def downgrade() -> None:
    """Премахва колоната image_url от таблицата products."""
    op.drop_column("products", "image_url")
