"""add user profile fields (about, avatar, created_at)

Revision ID: 0007
Revises: 0006
Create Date: 2027-01-02 15:10:00.000000

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0007"
down_revision: str | Sequence[str] | None = "0006"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("users", sa.Column("about", sa.String(length=300), nullable=True))
    op.add_column("users", sa.Column("avatar", sa.String(length=32), nullable=True))
    op.add_column(
        "users",
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.create_check_constraint(
        "ck_users_avatar",
        "users",
        "avatar IS NULL OR avatar IN ('plant', 'camera', 'mug', 'headphones', 'sneaker')",
    )


def downgrade() -> None:
    op.drop_constraint("ck_users_avatar", "users", type_="check")
    op.drop_column("users", "created_at")
    op.drop_column("users", "avatar")
    op.drop_column("users", "about")
