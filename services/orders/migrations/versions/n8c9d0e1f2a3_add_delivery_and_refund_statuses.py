"""add delivery and refund statuses to orders and shipments

Revision ID: n8c9d0e1f2a3
Revises: m7b8c9d0e1f2
Create Date: 2027-01-01 18:40:00.000000

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "n8c9d0e1f2a3"
down_revision: str | Sequence[str] | None = "m7b8c9d0e1f2"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.drop_constraint("ck_orders_status_valid", "orders", type_="check")
    op.create_check_constraint(
        "ck_orders_status_valid",
        "orders",
        "status IN ('pending_payment', 'payment_processing', 'paid', 'refund_pending', 'refunded', 'delivered', 'cancelled', 'expired')",
    )

    op.drop_constraint("ck_orders_fulfillment_status_valid", "orders", type_="check")
    op.create_check_constraint(
        "ck_orders_fulfillment_status_valid",
        "orders",
        "fulfillment_status IN ('unshipped', 'partially_shipped', 'shipped', 'partially_delivered', 'delivered')",
    )

    op.drop_constraint("ck_shipments_status_valid", "shipments", type_="check")
    op.create_check_constraint(
        "ck_shipments_status_valid",
        "shipments",
        "status IN ('unshipped', 'shipped', 'delivered')",
    )
    op.add_column(
        "shipments",
        sa.Column("delivered_at", sa.DateTime(timezone=True), nullable=True),
    )


def downgrade() -> None:
    op.drop_column("shipments", "delivered_at")

    op.drop_constraint("ck_shipments_status_valid", "shipments", type_="check")
    op.create_check_constraint(
        "ck_shipments_status_valid",
        "shipments",
        "status IN ('unshipped', 'shipped')",
    )

    op.drop_constraint("ck_orders_fulfillment_status_valid", "orders", type_="check")
    op.create_check_constraint(
        "ck_orders_fulfillment_status_valid",
        "orders",
        "fulfillment_status IN ('unshipped', 'partially_shipped', 'shipped')",
    )

    op.drop_constraint("ck_orders_status_valid", "orders", type_="check")
    op.create_check_constraint(
        "ck_orders_status_valid",
        "orders",
        "status IN ('pending_payment', 'payment_processing', 'paid', 'cancelled', 'expired')",
    )
