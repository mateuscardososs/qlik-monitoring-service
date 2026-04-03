"""Add min_permission_level to panels for per-panel permission floor

Revision ID: c2f4a1b6d7e8
Revises: b1a2c3d4e5f6
Create Date: 2026-01-12 18:00:00.000000
"""

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision = "c2f4a1b6d7e8"
down_revision = "b1a2c3d4e5f6"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "panels",
        sa.Column(
            "min_permission_level",
            sa.String(length=16),
            nullable=True,
            comment="Exige nivel minimo por painel; fallback DEFAULT_MIN_PERMISSION",
        ),
    )


def downgrade() -> None:
    op.drop_column("panels", "min_permission_level")
