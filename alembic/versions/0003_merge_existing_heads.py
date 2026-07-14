"""Merge existing migration heads

Revision ID: 0003_merge_heads
Revises: c2f4a1b6d7e8, 0002_sync_models
Create Date: 2026-07-09 00:00:00.000000
"""

from __future__ import annotations


revision = "0003_merge_heads"
down_revision = ("c2f4a1b6d7e8", "0002_sync_models")
branch_labels = None
depends_on = None


def upgrade() -> None:
    pass


def downgrade() -> None:
    pass
