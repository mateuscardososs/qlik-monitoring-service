"""Initial database schema"""

from __future__ import annotations

from alembic import op
import sqlalchemy as sa

revision = "0001_initial"
down_revision = None
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "panels",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("name", sa.String(length=255), nullable=False),
        sa.Column("file_name", sa.String(length=255), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
    )
    op.create_index("ix_panels_file_name", "panels", ["file_name"], unique=True)

    op.create_table(
        "panel_hashes",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("panel_id", sa.Integer(), sa.ForeignKey("panels.id"), nullable=False, unique=True),
        sa.Column("sha256", sa.String(length=64), nullable=False),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            server_onupdate=sa.func.now(),
            nullable=False,
        ),
    )

    op.create_table(
        "panel_snapshots",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("panel_id", sa.Integer(), sa.ForeignKey("panels.id"), nullable=False, unique=True),
        sa.Column("data", sa.JSON(), nullable=False),
        sa.Column(
            "captured_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            server_onupdate=sa.func.now(),
            nullable=False,
        ),
    )

    op.create_table(
        "phones",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("phone_e164", sa.String(length=20), nullable=False),
    )
    op.create_index("ix_phones_phone_e164", "phones", ["phone_e164"], unique=True)

    op.create_table(
        "phone_panel_permissions",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("phone_id", sa.Integer(), sa.ForeignKey("phones.id"), nullable=False),
        sa.Column("panel_id", sa.Integer(), sa.ForeignKey("panels.id"), nullable=False),
        sa.Column("permission_level", sa.String(length=16), nullable=False),
    )
    op.create_unique_constraint(
        "uq_phone_panel",
        "phone_panel_permissions",
        ["phone_id", "panel_id"],
    )


def downgrade() -> None:
    op.drop_constraint("uq_phone_panel", "phone_panel_permissions", type_="unique")
    op.drop_table("phone_panel_permissions")
    op.drop_index("ix_phones_phone_e164", table_name="phones")
    op.drop_table("phones")
    op.drop_table("panel_snapshots")
    op.drop_table("panel_hashes")
    op.drop_index("ix_panels_file_name", table_name="panels")
    op.drop_table("panels")
