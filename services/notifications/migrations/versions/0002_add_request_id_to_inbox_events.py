"""add nullable request_id to inbox_events

Revision ID: 0002_add_request_id_inbox
Revises: 0001_notifications_init
Create Date: 2026-12-30 15:10:00.000000

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0002_add_request_id_inbox"
down_revision: str | Sequence[str] | None = "0001_notifications_init"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "inbox_events",
        sa.Column("request_id", sa.String(length=64), nullable=True),
    )


def downgrade() -> None:
    op.drop_column("inbox_events", "request_id")
