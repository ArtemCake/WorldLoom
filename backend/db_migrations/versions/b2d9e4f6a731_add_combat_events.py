"""add combat events

Revision ID: b2d9e4f6a731
Revises: c3f8b2e6d914
Create Date: 2026-12-14 14:00:00.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

# revision identifiers, used by Alembic.
revision: str = 'b2d9e4f6a731'
down_revision: Union[str, Sequence[str], None] = 'c3f8b2e6d914'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """События правил, запускающие бой (ТЗ §6.4, ПР-17).

    Событие заявляет причину (нападение или обнаружение после провала
    скрытности) и предлагает состав; бой начинается после подтверждения
    состава мастером. Одно событие на сессию может ждать решения мастера.
    """
    op.create_table(
        'combat_events',
        sa.Column('id', postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column('session_id', postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column('event_code', sa.String(length=30), nullable=False),
        sa.Column('note', sa.String(length=500), nullable=True),
        sa.Column('proposed_order', postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column('order_mode', sa.String(length=20), server_default='sequential', nullable=False),
        sa.Column('order_sort', sa.String(length=20), server_default='manual', nullable=False),
        sa.Column('round_duration_seconds', sa.Integer(), nullable=True),
        sa.Column('status', sa.String(length=20), server_default='pending', nullable=False),
        sa.Column('created_by', postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column('decided_by', postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column('decided_at', sa.DateTime(timezone=True), nullable=True),
        sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
        sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
        sa.CheckConstraint(
            "event_code IN ('attack', 'stealth_failed')",
            name='ck_combat_events_code',
        ),
        sa.CheckConstraint(
            "status IN ('pending', 'started', 'declined', 'cancelled')",
            name='ck_combat_events_status',
        ),
        sa.CheckConstraint(
            "order_mode IN ('sequential', 'grouped', 'simultaneous')",
            name='ck_combat_events_order_mode',
        ),
        sa.CheckConstraint(
            "order_sort IN ('manual', 'initiative')",
            name='ck_combat_events_order_sort',
        ),
        sa.CheckConstraint(
            'round_duration_seconds IS NULL OR round_duration_seconds BETWEEN 1 AND 86400',
            name='ck_combat_events_round_duration',
        ),
        sa.CheckConstraint(
            "(status = 'pending' AND decided_at IS NULL AND decided_by IS NULL)"
            " OR (status <> 'pending' AND decided_at IS NOT NULL)",
            name='ck_combat_events_decision',
        ),
        sa.ForeignKeyConstraint(
            ['session_id'], ['sessions.id'],
            name='fk_combat_events_session_id', ondelete='CASCADE',
        ),
        sa.ForeignKeyConstraint(
            ['created_by'], ['users.id'],
            name='fk_combat_events_created_by', ondelete='SET NULL',
        ),
        sa.ForeignKeyConstraint(
            ['decided_by'], ['users.id'],
            name='fk_combat_events_decided_by', ondelete='SET NULL',
        ),
        sa.PrimaryKeyConstraint('id'),
    )
    op.create_index(op.f('ix_combat_events_session_id'), 'combat_events', ['session_id'], unique=False)
    op.create_index(op.f('ix_combat_events_created_by'), 'combat_events', ['created_by'], unique=False)
    op.create_index(op.f('ix_combat_events_decided_by'), 'combat_events', ['decided_by'], unique=False)
    op.create_index(
        'uq_combat_events_pending',
        'combat_events',
        ['session_id'],
        unique=True,
        postgresql_where=sa.text("status = 'pending'"),
    )


def downgrade() -> None:
    op.drop_index('uq_combat_events_pending', table_name='combat_events')
    op.drop_index(op.f('ix_combat_events_decided_by'), table_name='combat_events')
    op.drop_index(op.f('ix_combat_events_created_by'), table_name='combat_events')
    op.drop_index(op.f('ix_combat_events_session_id'), table_name='combat_events')
    op.drop_table('combat_events')
