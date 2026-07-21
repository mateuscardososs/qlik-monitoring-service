"""Add safe operational context to notification delivery history.

Revision ID: 0006_delivery_audit_context
Revises: 0005_notification_safety
Create Date: 2026-07-20 19:00:00.000000
"""

from __future__ import annotations

from alembic import op
import sqlalchemy as sa


revision = "0006_delivery_audit_context"
down_revision = "0005_notification_safety"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("notification_deliveries", sa.Column("trigger_type", sa.String(length=20), nullable=True))
    op.add_column("notification_deliveries", sa.Column("original_filter_config", sa.JSON(), nullable=True))
    op.add_column("notification_deliveries", sa.Column("resolved_filter_config", sa.JSON(), nullable=True))
    op.add_column("notification_deliveries", sa.Column("applied_selections", sa.JSON(), nullable=True))
    op.add_column("notification_deliveries", sa.Column("dedup_reason", sa.String(length=120), nullable=True))
    op.create_index(
        "ix_notification_deliveries_trigger_type",
        "notification_deliveries",
        ["trigger_type"],
        unique=False,
    )


def downgrade() -> None:
    op.drop_index("ix_notification_deliveries_trigger_type", table_name="notification_deliveries")
    op.drop_column("notification_deliveries", "dedup_reason")
    op.drop_column("notification_deliveries", "applied_selections")
    op.drop_column("notification_deliveries", "resolved_filter_config")
    op.drop_column("notification_deliveries", "original_filter_config")
    op.drop_column("notification_deliveries", "trigger_type")
