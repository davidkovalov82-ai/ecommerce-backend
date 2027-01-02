"""add user avatar_url field

Revision ID: 0008
Revises: 0007
Create Date: 2027-01-02 18:00:00.000000

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0008"
down_revision: str | Sequence[str] | None = "0007"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("users", sa.Column("avatar_url", sa.String(length=64), nullable=True))
    op.create_check_constraint(
        "ck_users_avatar_url",
        "users",
        "avatar_url IS NULL OR avatar_url ~ '^/media/[0-9a-f]{32}\\.webp$'",
    )


def downgrade() -> None:
    op.drop_constraint("ck_users_avatar_url", "users", type_="check")
    op.drop_column("users", "avatar_url")
