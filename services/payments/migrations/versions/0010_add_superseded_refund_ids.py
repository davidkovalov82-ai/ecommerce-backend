"""add superseded_stripe_refund_ids to payment_refunds

Revision ID: 0010
Revises: 0009
Create Date: 2027-01-01 19:25:00.000000

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0010"
down_revision: str | Sequence[str] | None = "0009"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "payment_refunds",
        sa.Column(
            "superseded_stripe_refund_ids",
            sa.JSON(),
            server_default=sa.text("'[]'"),
            nullable=False,
        ),
    )


def downgrade() -> None:
    op.drop_column("payment_refunds", "superseded_stripe_refund_ids")
