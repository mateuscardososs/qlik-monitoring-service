"""Add internal admin interface schema

Revision ID: 0004_admin_interface
Revises: 0003_merge_existing_heads
Create Date: 2026-07-09 00:05:00.000000
"""

from __future__ import annotations

from alembic import op
import sqlalchemy as sa


revision = "0004_admin_interface"
down_revision = "0003_merge_existing_heads"
branch_labels = None
depends_on = None


def _table_names() -> set[str]:
    return set(sa.inspect(op.get_bind()).get_table_names())


def _has_column(table_name: str, column_name: str) -> bool:
    inspector = sa.inspect(op.get_bind())
    if table_name not in inspector.get_table_names():
        return False
    return any(col["name"] == column_name for col in inspector.get_columns(table_name))


def _has_index(table_name: str, index_name: str) -> bool:
    inspector = sa.inspect(op.get_bind())
    if table_name not in inspector.get_table_names():
        return False
    return any(idx["name"] == index_name for idx in inspector.get_indexes(table_name))


def _add_column_if_missing(table_name: str, column: sa.Column) -> None:
    if not _has_column(table_name, column.name):
        op.add_column(table_name, column)


def upgrade() -> None:
    tables = _table_names()

    _add_column_if_missing("panels", sa.Column("description", sa.Text(), nullable=True))
    _add_column_if_missing("panels", sa.Column("filter_config", sa.JSON(), nullable=True))
    _add_column_if_missing("panels", sa.Column("updated_at", sa.DateTime(timezone=True), nullable=True))
    _add_column_if_missing("panels", sa.Column("is_active", sa.Boolean(), nullable=False, server_default="true"))

    _add_column_if_missing("contacts", sa.Column("name", sa.String(length=255), nullable=True))
    _add_column_if_missing("contacts", sa.Column("role", sa.String(length=120), nullable=True))
    _add_column_if_missing("contacts", sa.Column("department", sa.String(length=120), nullable=True))
    _add_column_if_missing("contacts", sa.Column("preferred_channel", sa.String(length=20), nullable=False, server_default="both"))
    _add_column_if_missing("contacts", sa.Column("is_active", sa.Boolean(), nullable=False, server_default="true"))
    _add_column_if_missing("contacts", sa.Column("created_at", sa.DateTime(timezone=True), nullable=True))
    _add_column_if_missing("contacts", sa.Column("updated_at", sa.DateTime(timezone=True), nullable=True))

    _add_column_if_missing("contact_panel_permissions", sa.Column("summary_mode", sa.String(length=20), nullable=False, server_default="full"))
    _add_column_if_missing("contact_panel_permissions", sa.Column("is_active", sa.Boolean(), nullable=False, server_default="true"))

    _add_column_if_missing("panel_notification_rules", sa.Column("object_id", sa.String(length=255), nullable=True))
    _add_column_if_missing("panel_notification_rules", sa.Column("channel", sa.String(length=20), nullable=False, server_default="both"))
    _add_column_if_missing("panel_notification_rules", sa.Column("cron_expression", sa.String(length=100), nullable=True))
    _add_column_if_missing("panel_notification_rules", sa.Column("is_active", sa.Boolean(), nullable=False, server_default="true"))

    _add_column_if_missing("panel_objects", sa.Column("is_active", sa.Boolean(), nullable=False, server_default="true"))
    _add_column_if_missing("panel_objects", sa.Column("last_read_at", sa.DateTime(timezone=True), nullable=True))
    _add_column_if_missing("panel_objects", sa.Column("last_value", sa.JSON(), nullable=True))
    if not _has_index("panel_objects", "uq_panel_objects_panel_object_id"):
        op.create_index("uq_panel_objects_panel_object_id", "panel_objects", ["panel_id", "object_id"], unique=True)

    if "admin_users" not in tables:
        op.create_table(
            "admin_users",
            sa.Column("id", sa.Integer(), primary_key=True),
            sa.Column("username", sa.String(length=120), nullable=False),
            sa.Column("password_hash", sa.String(length=255), nullable=False),
            sa.Column("is_active", sa.Boolean(), nullable=False, server_default="true"),
            sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
            sa.Column("updated_at", sa.DateTime(timezone=True), nullable=True),
        )
        op.create_index(op.f("ix_admin_users_username"), "admin_users", ["username"], unique=True)

    if "notification_deliveries" not in tables:
        op.create_table(
            "notification_deliveries",
            sa.Column("id", sa.Integer(), primary_key=True),
            sa.Column("panel_id", sa.Integer(), sa.ForeignKey("panels.id"), nullable=True),
            sa.Column("panel_object_id", sa.Integer(), sa.ForeignKey("panel_objects.id"), nullable=True),
            sa.Column("contact_id", sa.Integer(), sa.ForeignKey("contacts.id"), nullable=True),
            sa.Column("channel", sa.String(length=20), nullable=False),
            sa.Column("status", sa.String(length=20), nullable=False),
            sa.Column("summary", sa.Text(), nullable=True),
            sa.Column("message", sa.Text(), nullable=True),
            sa.Column("error", sa.Text(), nullable=True),
            sa.Column("attempts", sa.Integer(), nullable=False, server_default="1"),
            sa.Column("provider_response", sa.JSON(), nullable=True),
            sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        )
        op.create_index(op.f("ix_notification_deliveries_panel_id"), "notification_deliveries", ["panel_id"], unique=False)
        op.create_index(op.f("ix_notification_deliveries_contact_id"), "notification_deliveries", ["contact_id"], unique=False)
        op.create_index(op.f("ix_notification_deliveries_status"), "notification_deliveries", ["status"], unique=False)

    if "system_runs" not in tables:
        op.create_table(
            "system_runs",
            sa.Column("id", sa.Integer(), primary_key=True),
            sa.Column("process_name", sa.String(length=50), nullable=False),
            sa.Column("started_at", sa.DateTime(timezone=True), nullable=False),
            sa.Column("finished_at", sa.DateTime(timezone=True), nullable=True),
            sa.Column("status", sa.String(length=20), nullable=False),
            sa.Column("error", sa.Text(), nullable=True),
            sa.Column("details", sa.JSON(), nullable=True),
        )
        op.create_index(op.f("ix_system_runs_process_name"), "system_runs", ["process_name"], unique=False)


def downgrade() -> None:
    tables = _table_names()
    if "system_runs" in tables:
        op.drop_table("system_runs")
    if "notification_deliveries" in tables:
        op.drop_table("notification_deliveries")
    if "admin_users" in tables:
        op.drop_table("admin_users")
    if _has_index("panel_objects", "uq_panel_objects_panel_object_id"):
        op.drop_index("uq_panel_objects_panel_object_id", table_name="panel_objects")
