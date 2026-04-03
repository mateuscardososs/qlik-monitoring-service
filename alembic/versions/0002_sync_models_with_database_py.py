"""Sync models with current SQLAlchemy definitions

Revision ID: 0002_sync_models_with_database_py
Revises: b1a2c3d4e5f6
Create Date: 2025-12-12 00:00:00.000000
"""

from __future__ import annotations

from alembic import op
import sqlalchemy as sa
from sqlalchemy import func
from sqlalchemy.engine.reflection import Inspector

# revision identifiers, used by Alembic.
revision = "0002_sync_models_with_database_py"
down_revision = "b1a2c3d4e5f6"
branch_labels = None
depends_on = None


def _has_table(inspector: Inspector, table_name: str) -> bool:
    return table_name in inspector.get_table_names()


def _has_column(inspector: Inspector, table_name: str, column_name: str) -> bool:
    try:
        columns = inspector.get_columns(table_name)
    except Exception:
        return False
    return any(col.get("name") == column_name for col in columns)


def upgrade() -> None:
    bind = op.get_bind()
    inspector = sa.inspect(bind)

    # panels.qlik_app_id
    if _has_table(inspector, "panels") and not _has_column(inspector, "panels", "qlik_app_id"):
        op.add_column("panels", sa.Column("qlik_app_id", sa.String(length=255), nullable=True))

    # panel_notification_rules table
    if not _has_table(inspector, "panel_notification_rules"):
        op.create_table(
            "panel_notification_rules",
            sa.Column("panel_id", sa.Integer(), sa.ForeignKey("panels.id"), primary_key=True),
            sa.Column("frequency", sa.String(length=32), nullable=False),
            sa.Column("last_sent_at", sa.DateTime(timezone=True), nullable=True),
            sa.Column("interval_seconds", sa.Integer(), nullable=True),
            sa.Column("send_if_no_change", sa.Boolean(), nullable=True, server_default="false", default=False),
        )

    # panel_objects table
    if not _has_table(inspector, "panel_objects"):
        op.create_table(
            "panel_objects",
            sa.Column("id", sa.Integer(), primary_key=True),
            sa.Column("panel_id", sa.Integer(), sa.ForeignKey("panels.id", ondelete="CASCADE"), nullable=False),
            sa.Column("object_id", sa.String(length=255), nullable=False),
            sa.Column("object_type", sa.String(length=50), nullable=True),
            sa.Column("name", sa.String(length=255), nullable=True),
            sa.Column("position", sa.Integer(), nullable=True),
            sa.Column(
                "created_at",
                sa.DateTime(timezone=True),
                nullable=False,
                server_default=func.now(),
            ),
        )


def downgrade() -> None:
    bind = op.get_bind()
    inspector = sa.inspect(bind)

    if _has_table(inspector, "panel_objects"):
        op.drop_table("panel_objects")

    if _has_table(inspector, "panel_notification_rules"):
        op.drop_table("panel_notification_rules")

    if _has_table(inspector, "panels") and _has_column(inspector, "panels", "qlik_app_id"):
        op.drop_column("panels", "qlik_app_id")
