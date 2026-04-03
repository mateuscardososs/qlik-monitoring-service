"""Create initial database schema including contacts and schedule columns

Revision ID: b1a2c3d4e5f6
Revises:
Create Date: 2025-10-22 18:00:00.000000
"""
from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision = 'b1a2c3d4e5f6'
down_revision = None # Esta é a primeira migração
branch_labels = None
depends_on = None


def upgrade() -> None:
    # Cria a tabela panels com as colunas de agendamento
    op.create_table(
        "panels",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("name", sa.String(length=255), nullable=False),
        sa.Column("file_name", sa.String(length=255), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column( # Coluna de agendamento
            'schedule_cron',
            sa.String(length=100),
            nullable=True,
            comment="Ex: '0 8 * * *' para 8h todo dia"
        ),
        sa.Column( # Coluna de controle de agendamento
            'last_scheduled_notification_at',
            sa.DateTime(timezone=True),
            nullable=True
        ),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(op.f("ix_panels_file_name"), "panels", ["file_name"], unique=True)

    # Cria a tabela contacts
    op.create_table('contacts',
        sa.Column('id', sa.Integer(), nullable=False),
        sa.Column('phone_e164', sa.String(length=20), nullable=True),
        sa.Column('email', sa.String(length=255), nullable=True),
        sa.PrimaryKeyConstraint('id')
    )
    op.create_index(op.f('ix_contacts_email'), 'contacts', ['email'], unique=True)
    op.create_index(op.f('ix_contacts_phone_e164'), 'contacts', ['phone_e164'], unique=True)

    # Cria a tabela panel_hashes
    op.create_table(
        "panel_hashes",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("panel_id", sa.Integer(), nullable=False),
        sa.Column("sha256", sa.String(length=64), nullable=False),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(
            ["panel_id"],
            ["panels.id"],
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("panel_id"),
    )

    # Cria a tabela panel_snapshots
    op.create_table(
        "panel_snapshots",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("panel_id", sa.Integer(), nullable=False),
        sa.Column("data", sa.JSON(), nullable=False),
        sa.Column(
            "captured_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(
            ["panel_id"],
            ["panels.id"],
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("panel_id"),
    )

    # Cria a tabela panel_semantic_snapshots
    op.create_table(
        "panel_semantic_snapshots",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("panel_id", sa.Integer(), nullable=False),
        sa.Column("data", sa.JSON(), nullable=False),
        sa.Column(
            "captured_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(["panel_id"], ["panels.id"]),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("panel_id"),
    )

    # Cria a tabela contact_panel_permissions
    op.create_table('contact_panel_permissions',
        sa.Column('id', sa.Integer(), nullable=False),
        sa.Column('contact_id', sa.Integer(), nullable=False),
        sa.Column('panel_id', sa.Integer(), nullable=False),
        sa.Column('permission_level', sa.String(length=16), nullable=False),
        sa.ForeignKeyConstraint(['contact_id'], ['contacts.id'], ),
        sa.ForeignKeyConstraint(['panel_id'], ['panels.id'], ),
        sa.PrimaryKeyConstraint('id'),
        sa.UniqueConstraint('contact_id', 'panel_id', name='uq_contact_panel')
    )


def downgrade() -> None:
    # Remove as tabelas na ordem inversa da criação para respeitar as chaves estrangeiras
    op.drop_table('panel_semantic_snapshots')
    op.drop_table('contact_panel_permissions')
    op.drop_table('panel_snapshots')
    op.drop_table('panel_hashes')
    op.drop_index(op.f('ix_contacts_phone_e164'), table_name='contacts')
    op.drop_index(op.f('ix_contacts_email'), table_name='contacts')
    op.drop_table('contacts')
    op.drop_index(op.f('ix_panels_file_name'), table_name='panels')
    op.drop_table('panels')

