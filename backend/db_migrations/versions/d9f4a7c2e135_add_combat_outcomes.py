"""add combat outcomes

Revision ID: d9f4a7c2e135
Revises: b2d9e4f6a731
Create Date: 2026-12-14 16:00:00.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

# revision identifiers, used by Alembic.
revision: str = 'd9f4a7c2e135'
down_revision: Union[str, Sequence[str], None] = 'b2d9e4f6a731'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Исходы стороны, завершающие бой по правилам (ТЗ §6.4, ПР-17).

    Нейтрализация, сдача или побег стороны — повод завершить бой без
    ручного перебора участников. Исход заявляет сторона (имя участника или
    группа очереди), применяет его мастер; один исход на сессию может ждать
    решения мастера.
    """
    op.create_table(
        'combat_outcomes',
        sa.Column('id', postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column('session_id', postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column('side_key', sa.String(length=100), nullable=False),
        sa.Column('outcome_code', sa.String(length=20), nullable=False),
        sa.Column('note', sa.String(length=500), nullable=True),
        sa.Column('status', sa.String(length=20), server_default='pending', nullable=False),
        sa.Column('created_by', postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column('decided_by', postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column('decided_at', sa.DateTime(timezone=True), nullable=True),
        sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
        sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
        sa.CheckConstraint(
            "outcome_code IN ('neutralized', 'surrender', 'fled')",
            name='ck_combat_outcomes_code',
        ),
        sa.CheckConstraint(
            "status IN ('pending', 'applied', 'declined', 'cancelled')",
            name='ck_combat_outcomes_status',
        ),
        sa.CheckConstraint(
            "(status = 'pending' AND decided_at IS NULL AND decided_by IS NULL)"
            " OR (status <> 'pending' AND decided_at IS NOT NULL)",
            name='ck_combat_outcomes_decision',
        ),
        sa.ForeignKeyConstraint(
            ['session_id'], ['sessions.id'],
            name='fk_combat_outcomes_session_id', ondelete='CASCADE',
        ),
        sa.ForeignKeyConstraint(
            ['created_by'], ['users.id'],
            name='fk_combat_outcomes_created_by', ondelete='SET NULL',
        ),
        sa.ForeignKeyConstraint(
            ['decided_by'], ['users.id'],
            name='fk_combat_outcomes_decided_by', ondelete='SET NULL',
        ),
        sa.PrimaryKeyConstraint('id'),
    )
    op.create_index(op.f('ix_combat_outcomes_session_id'), 'combat_outcomes', ['session_id'], unique=False)
    op.create_index(op.f('ix_combat_outcomes_created_by'), 'combat_outcomes', ['created_by'], unique=False)
    op.create_index(op.f('ix_combat_outcomes_decided_by'), 'combat_outcomes', ['decided_by'], unique=False)
    op.create_index(
        'uq_combat_outcomes_pending',
        'combat_outcomes',
        ['session_id'],
        unique=True,
        postgresql_where=sa.text("status = 'pending'"),
    )


def downgrade() -> None:
    op.drop_index('uq_combat_outcomes_pending', table_name='combat_outcomes')
    op.drop_index(op.f('ix_combat_outcomes_decided_by'), table_name='combat_outcomes')
    op.drop_index(op.f('ix_combat_outcomes_created_by'), table_name='combat_outcomes')
    op.drop_index(op.f('ix_combat_outcomes_session_id'), table_name='combat_outcomes')
    op.drop_table('combat_outcomes')
