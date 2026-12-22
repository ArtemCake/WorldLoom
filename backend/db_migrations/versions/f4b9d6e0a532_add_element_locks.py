"""add game system element locks

Revision ID: f4b9d6e0a532
Revises: e5a8c2f4d719
Create Date: 2026-12-20 12:00:00.000000

Сессионные блокировки отдельных элементов черновика системы (ПР-07, ОЭ-12):
владелец и срок удержания, освобождение владельцем или по истечении срока.
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

# revision identifiers, used by Alembic.
revision: str = 'f4b9d6e0a532'
down_revision: Union[str, Sequence[str], None] = 'e5a8c2f4d719'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Добавить сессионные блокировки элементов черновика системы."""
    op.create_table(
        'game_system_element_locks',
        sa.Column('id', postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column('system_id', postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column('element', sa.String(length=20), nullable=False),
        sa.Column('owner_id', postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column('acquired_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
        sa.Column('expires_at', sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(
            "element IN ('mechanic', 'text')",
            name='ck_game_system_element_locks_element',
        ),
        sa.ForeignKeyConstraint(['system_id'], ['game_systems.id'], ondelete='CASCADE'),
        sa.ForeignKeyConstraint(['owner_id'], ['users.id'], ondelete='CASCADE'),
        sa.PrimaryKeyConstraint('id'),
        sa.UniqueConstraint('system_id', 'element', name='uq_element_lock_system_element'),
    )
    op.create_index(
        op.f('ix_game_system_element_locks_system_id'),
        'game_system_element_locks',
        ['system_id'],
        unique=False,
    )
    op.create_index(
        op.f('ix_game_system_element_locks_owner_id'),
        'game_system_element_locks',
        ['owner_id'],
        unique=False,
    )


def downgrade() -> None:
    """Удалить сессионные блокировки элементов черновика системы."""
    op.drop_index(op.f('ix_game_system_element_locks_owner_id'), table_name='game_system_element_locks')
    op.drop_index(op.f('ix_game_system_element_locks_system_id'), table_name='game_system_element_locks')
    op.drop_table('game_system_element_locks')