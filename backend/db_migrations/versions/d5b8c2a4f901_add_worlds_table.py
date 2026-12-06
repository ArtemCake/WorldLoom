"""add worlds table and game world binding

Revision ID: d5b8c2a4f901
Revises: c4a9e1f7b236
Create Date: 2026-12-05 14:40:00.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

# revision identifiers, used by Alembic.
revision: str = 'd5b8c2a4f901'
down_revision: Union[str, Sequence[str], None] = 'c4a9e1f7b236'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Создать миры и привязать к ним игры (ТЗ §5)."""
    op.create_table(
        'worlds',
        sa.Column('id', postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column('name', sa.String(length=100), nullable=False),
        sa.Column('slug', sa.String(length=100), nullable=False),
        sa.Column('description', sa.Text(), nullable=True),
        sa.Column('system_id', postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column('owner_id', postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column('visibility_scope', sa.String(length=50), server_default='private', nullable=False),
        sa.Column('is_active', sa.Boolean(), nullable=False),
        sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
        sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
        sa.CheckConstraint(
            "visibility_scope IN ('private', 'limited', 'public')",
            name='ck_worlds_visibility_scope',
        ),
        sa.ForeignKeyConstraint(['owner_id'], ['users.id'], ondelete='SET NULL'),
        sa.ForeignKeyConstraint(['system_id'], ['game_systems.id'], ondelete='RESTRICT'),
        sa.PrimaryKeyConstraint('id'),
        sa.UniqueConstraint('name', name='uq_worlds_name'),
        sa.UniqueConstraint('slug', name='uq_worlds_slug'),
    )
    op.create_index(op.f('ix_worlds_owner_id'), 'worlds', ['owner_id'], unique=False)
    op.create_index(op.f('ix_worlds_system_id'), 'worlds', ['system_id'], unique=False)

    # Мир игры необязателен: ваншот может не иметь мира (ТЗ §5).
    op.add_column(
        'games',
        sa.Column('world_id', postgresql.UUID(as_uuid=True), nullable=True),
    )
    op.create_index(op.f('ix_games_world_id'), 'games', ['world_id'], unique=False)
    op.create_foreign_key(
        'fk_games_world_id',
        'games',
        'worlds',
        ['world_id'],
        ['id'],
        ondelete='RESTRICT',
    )

    # Формат игры независим от наличия мира.
    op.add_column(
        'games',
        sa.Column('campaign_format', sa.String(length=20), server_default='campaign', nullable=False),
    )


def downgrade() -> None:
    """Снять привязку мира с игр и удалить таблицу миров."""
    op.drop_column('games', 'campaign_format')
    op.drop_constraint('fk_games_world_id', 'games', type_='foreignkey')
    op.drop_index(op.f('ix_games_world_id'), table_name='games')
    op.drop_column('games', 'world_id')

    op.drop_index(op.f('ix_worlds_system_id'), table_name='worlds')
    op.drop_index(op.f('ix_worlds_owner_id'), table_name='worlds')
    op.drop_table('worlds')
