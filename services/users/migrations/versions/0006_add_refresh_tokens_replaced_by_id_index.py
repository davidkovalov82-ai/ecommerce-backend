"""add index on refresh_tokens.replaced_by_id

Revision ID: 0006
Revises: 0005
Create Date: 2027-01-01 20:30:00.000000

"""

from collections.abc import Sequence

from alembic import op

revision: str = "0006"
down_revision: str | Sequence[str] | None = "0005"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_index(
        "ix_refresh_tokens_replaced_by_id",
        "refresh_tokens",
        ["replaced_by_id"],
    )


def downgrade() -> None:
    op.drop_index("ix_refresh_tokens_replaced_by_id", table_name="refresh_tokens")
