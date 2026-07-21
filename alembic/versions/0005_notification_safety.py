"""Add notification pause, scheduling and deduplication controls.

Revision ID: 0005_notification_safety
Revises: 0004_admin
Create Date: 2026-07-20 18:00:00.000000
"""

from __future__ import annotations

from alembic import op
import sqlalchemy as sa


revision = "0005_notification_safety"
down_revision = "0004_admin"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "panels",
        sa.Column("notifications_paused", sa.Boolean(), nullable=False, server_default=sa.false()),
    )
    op.add_column(
        "panel_notification_rules",
        sa.Column("notifications_paused", sa.Boolean(), nullable=False, server_default=sa.false()),
    )
    op.add_column(
        "panel_notification_rules",
        sa.Column("last_checked_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.add_column(
        "panel_notification_rules",
        sa.Column("next_run_at", sa.DateTime(timezone=True), nullable=True),
    )

    op.add_column("notification_deliveries", sa.Column("rule_panel_id", sa.Integer(), nullable=True))
    op.add_column(
        "notification_deliveries",
        sa.Column("reference_period", sa.String(length=120), nullable=True),
    )
    op.add_column(
        "notification_deliveries",
        sa.Column("dedup_key", sa.String(length=64), nullable=True),
    )
    op.create_index(
        "ix_notification_deliveries_rule_panel_id",
        "notification_deliveries",
        ["rule_panel_id"],
        unique=False,
    )
    op.create_index(
        "ix_notification_deliveries_reference_period",
        "notification_deliveries",
        ["reference_period"],
        unique=False,
    )
    op.create_index(
        "ix_notification_deliveries_dedup_key",
        "notification_deliveries",
        ["dedup_key"],
        unique=True,
    )

    op.create_table(
        "notification_controls",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("notifications_paused", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.func.now(),
        ),
    )
    op.execute(
        sa.text(
            "INSERT INTO notification_controls (id, notifications_paused) "
            "VALUES (1, false)"
        )
    )


def downgrade() -> None:
    op.drop_table("notification_controls")
    op.drop_index("ix_notification_deliveries_dedup_key", table_name="notification_deliveries")
    op.drop_index("ix_notification_deliveries_reference_period", table_name="notification_deliveries")
    op.drop_index("ix_notification_deliveries_rule_panel_id", table_name="notification_deliveries")
    op.drop_column("notification_deliveries", "dedup_key")
    op.drop_column("notification_deliveries", "reference_period")
    op.drop_column("notification_deliveries", "rule_panel_id")
    op.drop_column("panel_notification_rules", "next_run_at")
    op.drop_column("panel_notification_rules", "last_checked_at")
    op.drop_column("panel_notification_rules", "notifications_paused")
    op.drop_column("panels", "notifications_paused")
