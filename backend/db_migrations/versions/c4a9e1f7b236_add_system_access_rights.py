"""add game system ownership and access grants

Revision ID: c4a9e1f7b236
Revises: 8f2a1b3c4d5e
Create Date: 2026-12-05 09:15:00.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

# revision identifiers, used by Alembic.
revision: str = 'c4a9e1f7b236'
down_revision: Union[str, Sequence[str], None] = 'b7d4e9f2c310'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Добавить владельца, область видимости и делегированные роли системы."""
    op.add_column(
        'game_systems',
        sa.Column('owner_id', postgresql.UUID(as_uuid=True), nullable=True),
    )
    op.create_index(
        op.f('ix_game_systems_owner_id'),
        'game_systems',
        ['owner_id'],
        unique=False,
    )
    op.create_foreign_key(
        'fk_game_systems_owner_id',
        'game_systems',
        'users',
        ['owner_id'],
        ['id'],
        ondelete='SET NULL',
    )
    op.add_column(
        'game_systems',
        sa.Column(
            'visibility_scope',
            sa.String(length=50),
            server_default='public',
            nullable=False,
        ),
    )
    op.create_check_constraint(
        'ck_game_systems_visibility_scope',
        'game_systems',
        "visibility_scope IN ('private', 'limited', 'public')",
    )

    op.create_table(
        'game_system_access_grants',
        sa.Column('id', postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column('system_id', postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column('user_id', postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column('role', sa.String(length=20), server_default='viewer', nullable=False),
        sa.Column('granted_by', postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column('is_active', sa.Boolean(), nullable=False),
        sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
        sa.CheckConstraint(
            "role IN ('editor', 'viewer')",
            name='ck_game_system_access_grants_role',
        ),
        sa.ForeignKeyConstraint(['granted_by'], ['users.id'], ondelete='SET NULL'),
        sa.ForeignKeyConstraint(['system_id'], ['game_systems.id'], ondelete='CASCADE'),
        sa.ForeignKeyConstraint(['user_id'], ['users.id'], ondelete='CASCADE'),
        sa.PrimaryKeyConstraint('id'),
        sa.UniqueConstraint('system_id', 'user_id', name='uq_system_access_grant_system_user'),
    )
    op.create_index(
        op.f('ix_game_system_access_grants_system_id'),
        'game_system_access_grants',
        ['system_id'],
        unique=False,
    )
    op.create_index(
        op.f('ix_game_system_access_grants_user_id'),
        'game_system_access_grants',
        ['user_id'],
        unique=False,
    )


def downgrade() -> None:
    """Снять делегированные роли, видимость и владельца системы."""
    op.drop_index(op.f('ix_game_system_access_grants_user_id'), table_name='game_system_access_grants')
    op.drop_index(op.f('ix_game_system_access_grants_system_id'), table_name='game_system_access_grants')
    op.drop_table('game_system_access_grants')

    op.drop_constraint('ck_game_systems_visibility_scope', 'game_systems', type_='check')
    op.drop_column('game_systems', 'visibility_scope')
    op.drop_constraint('fk_game_systems_owner_id', 'game_systems', type_='foreignkey')
    op.drop_index(op.f('ix_game_systems_owner_id'), table_name='game_systems')
    op.drop_column('game_systems', 'owner_id')
