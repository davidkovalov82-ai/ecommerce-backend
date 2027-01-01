"""add payment_refunds table and stripe_payment_intent_id

Revision ID: 0008
Revises: 0007
Create Date: 2027-01-01 18:30:00.000000

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0008"
down_revision: str | Sequence[str] | None = "0007"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "stripe_checkout_sessions",
        sa.Column("stripe_payment_intent_id", sa.String(length=255), nullable=True),
    )

    op.drop_constraint(
        "ck_payment_outbox_event_type_valid",
        "payment_outbox_events",
        type_="check",
    )
    op.create_check_constraint(
        "ck_payment_outbox_event_type_valid",
        "payment_outbox_events",
        "event_type IN ("
        "'payment.succeeded', "
        "'payment.processing', "
        "'payment.failed', "
        "'payment.expired', "
        "'payment.cancelled', "
        "'payment.refunded', "
        "'payment.refund_failed'"
        ")",
    )

    op.drop_constraint(
        "ck_payment_discrepancies_source_valid",
        "payment_discrepancies",
        type_="check",
    )
    op.create_check_constraint(
        "ck_payment_discrepancies_source_valid",
        "payment_discrepancies",
        "source IN ('webhook', 'reconcile', 'cancel_conflict', 'checkout', 'refund')",
    )

    op.create_table(
        "payment_refunds",
        sa.Column("id", sa.BigInteger(), autoincrement=True, nullable=False),
        sa.Column("order_id", sa.BigInteger(), nullable=False),
        sa.Column("payment_attempt_id", sa.BigInteger(), nullable=False),
        sa.Column("idempotency_key", sa.String(length=100), nullable=False),
        sa.Column("stripe_payment_intent_id", sa.String(length=255), nullable=True),
        sa.Column("stripe_refund_id", sa.String(length=255), nullable=True),
        sa.Column("amount_minor", sa.BigInteger(), nullable=False),
        sa.Column("currency", sa.String(length=3), nullable=False),
        sa.Column("mode", sa.String(length=10), server_default="test", nullable=False),
        sa.Column(
            "status", sa.String(length=30), server_default="pending", nullable=False
        ),
        sa.Column("retry_count", sa.Integer(), server_default="0", nullable=False),
        sa.Column(
            "next_retry_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
        sa.Column("last_error", sa.String(length=1000), nullable=True),
        sa.Column("request_id", sa.String(length=64), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
        sa.Column("completed_at", sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint(
            "status IN ('pending', 'submitting', 'pending_confirmation', 'succeeded', 'failed')",
            name="ck_payment_refunds_status_valid",
        ),
        sa.CheckConstraint(
            "amount_minor >= 0",
            name="ck_payment_refunds_amount_minor_non_negative",
        ),
        sa.CheckConstraint("currency = 'EUR'", name="ck_payment_refunds_currency_eur"),
        sa.CheckConstraint(
            "mode IN ('test', 'live')", name="ck_payment_refunds_mode_valid"
        ),
        sa.ForeignKeyConstraint(
            ["payment_attempt_id"],
            ["payment_attempts.id"],
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("order_id", name="uq_payment_refunds_order_id"),
        sa.UniqueConstraint(
            "idempotency_key", name="uq_payment_refunds_idempotency_key"
        ),
        sa.UniqueConstraint(
            "stripe_refund_id", name="uq_payment_refunds_stripe_refund_id"
        ),
    )
    op.create_index(
        "ix_payment_refunds_status_next_retry",
        "payment_refunds",
        ["status", "next_retry_at"],
        unique=False,
    )
    op.create_index(
        "ix_payment_refunds_attempt_id",
        "payment_refunds",
        ["payment_attempt_id"],
        unique=False,
    )


def downgrade() -> None:
    op.drop_index("ix_payment_refunds_attempt_id", table_name="payment_refunds")
    op.drop_index("ix_payment_refunds_status_next_retry", table_name="payment_refunds")
    op.drop_table("payment_refunds")

    op.drop_constraint(
        "ck_payment_discrepancies_source_valid",
        "payment_discrepancies",
        type_="check",
    )
    op.create_check_constraint(
        "ck_payment_discrepancies_source_valid",
        "payment_discrepancies",
        "source IN ('webhook', 'reconcile', 'cancel_conflict', 'checkout')",
    )

    op.drop_constraint(
        "ck_payment_outbox_event_type_valid",
        "payment_outbox_events",
        type_="check",
    )
    op.create_check_constraint(
        "ck_payment_outbox_event_type_valid",
        "payment_outbox_events",
        "event_type IN ("
        "'payment.succeeded', "
        "'payment.processing', "
        "'payment.failed', "
        "'payment.expired', "
        "'payment.cancelled'"
        ")",
    )

    op.drop_column("stripe_checkout_sessions", "stripe_payment_intent_id")
