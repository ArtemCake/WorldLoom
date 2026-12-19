"""add game rollbacks

Revision ID: e5a8c2f4d719
Revises: d9f4a7c2e135
Create Date: 2026-12-19 12:00:00.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

# revision identifiers, used by Alembic.
revision: str = 'e5a8c2f4d719'
down_revision: Union[str, Sequence[str], None] = 'd9f4a7c2e135'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
	"""Факт отката игровой сессии (ТЗ §8, ПР-24).

	Одна строка на каждый откат мастера: кто, когда и какую сессию откатил.
	Перечень отменённых действий не хранится — это требование ТЗ: остаётся
	только факт отката. Реплики пользователей, чаты профилей и
	административный аудит откат не затрагивает.
	"""
	op.create_table(
		'game_rollbacks',
		sa.Column('id', postgresql.UUID(as_uuid=True), nullable=False),
		sa.Column('session_id', postgresql.UUID(as_uuid=True), nullable=False),
		sa.Column('actor_id', postgresql.UUID(as_uuid=True), nullable=True),
		sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
		sa.ForeignKeyConstraint(
			['session_id'], ['sessions.id'],
			name='fk_game_rollbacks_session_id', ondelete='CASCADE',
		),
		sa.ForeignKeyConstraint(
			['actor_id'], ['users.id'],
			name='fk_game_rollbacks_actor_id', ondelete='SET NULL',
		),
		sa.PrimaryKeyConstraint('id'),
	)
	op.create_index(op.f('ix_game_rollbacks_session_id'), 'game_rollbacks', ['session_id'], unique=False)
	op.create_index(op.f('ix_game_rollbacks_actor_id'), 'game_rollbacks', ['actor_id'], unique=False)


def downgrade() -> None:
	op.drop_index(op.f('ix_game_rollbacks_actor_id'), table_name='game_rollbacks')
	op.drop_index(op.f('ix_game_rollbacks_session_id'), table_name='game_rollbacks')
	op.drop_table('game_rollbacks')