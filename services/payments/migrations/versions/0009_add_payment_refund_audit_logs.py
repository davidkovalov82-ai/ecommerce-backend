"""add payment_refund_audit_logs table

Revision ID: 0009
Revises: 0008
Create Date: 2027-01-01 19:00:00.000000

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0009"
down_revision: str | Sequence[str] | None = "0008"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "payment_refund_audit_logs",
        sa.Column("id", sa.BigInteger(), autoincrement=True, nullable=False),
        sa.Column("refund_id", sa.BigInteger(), nullable=True),
        sa.Column("order_id", sa.BigInteger(), nullable=True),
        sa.Column("actor", sa.String(length=128), nullable=False),
        sa.Column("action", sa.String(length=40), nullable=False),
        sa.Column("outcome", sa.String(length=60), nullable=False),
        sa.Column("stripe_refund_id", sa.String(length=255), nullable=True),
        sa.Column("details", sa.JSON(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
        sa.CheckConstraint(
            "action IN ('inspect', 'reconcile', 'retry')",
            name="ck_payment_refund_audit_logs_action_valid",
        ),
        sa.ForeignKeyConstraint(
            ["refund_id"],
            ["payment_refunds.id"],
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        "ix_payment_refund_audit_logs_order_id",
        "payment_refund_audit_logs",
        ["order_id"],
        unique=False,
    )
    op.create_index(
        "ix_payment_refund_audit_logs_refund_id",
        "payment_refund_audit_logs",
        ["refund_id"],
        unique=False,
    )
    op.create_index(
        "ix_payment_refund_audit_logs_created_at",
        "payment_refund_audit_logs",
        ["created_at"],
        unique=False,
    )


def downgrade() -> None:
    op.drop_index(
        "ix_payment_refund_audit_logs_created_at",
        table_name="payment_refund_audit_logs",
    )
    op.drop_index(
        "ix_payment_refund_audit_logs_refund_id",
        table_name="payment_refund_audit_logs",
    )
    op.drop_index(
        "ix_payment_refund_audit_logs_order_id",
        table_name="payment_refund_audit_logs",
    )
    op.drop_table("payment_refund_audit_logs")
