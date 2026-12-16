"""add npc knowledge and hearing

Revision ID: d8f2a5c1e947
Revises: c9e4b7d21a68
Create Date: 2026-12-11 22:10:00.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

# revision identifiers, used by Alembic.
revision: str = 'd8f2a5c1e947'
down_revision: Union[str, Sequence[str], None] = 'c9e4b7d21a68'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
	"""Знания НПС от мастера и слух (ТЗ §6.4, ПР-18).

	Отдельная таблица знаний: НПС не получает полного состояния игры, поэтому
	раскрытые мастером позиции и заметки живут отдельно от расчёта восприятия.
	Слух — радиус на той же настройке поведения, слух не хранит историю.
	"""
	op.add_column(
		'game_npc_behaviours',
		sa.Column('hearing_radius', sa.Integer(), server_default='0', nullable=False),
	)
	op.create_check_constraint(
		'ck_game_npc_behaviours_hearing_radius',
		'game_npc_behaviours',
		'hearing_radius >= 0 AND hearing_radius <= 60',
	)
	op.create_table(
		'game_npc_knowledges',
		sa.Column('id', postgresql.UUID(as_uuid=True), nullable=False),
		sa.Column('game_id', postgresql.UUID(as_uuid=True), nullable=False),
		sa.Column('npc_id', postgresql.UUID(as_uuid=True), nullable=False),
		sa.Column('source', sa.String(length=20), server_default='master', nullable=False),
		sa.Column('kind', sa.String(length=20), server_default='note', nullable=False),
		sa.Column('payload_json', postgresql.JSONB(astext_type=sa.Text()), server_default='{}', nullable=False),
		sa.Column('created_by', postgresql.UUID(as_uuid=True), nullable=False),
		sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
		sa.CheckConstraint(
			"source IN ('master', 'message')",
			name='ck_game_npc_knowledges_source',
		),
		sa.CheckConstraint(
			"kind IN ('target_position', 'note')",
			name='ck_game_npc_knowledges_kind',
		),
		sa.ForeignKeyConstraint(
			['game_id'], ['games.id'],
			name='fk_game_npc_knowledges_game_id', ondelete='CASCADE',
		),
		sa.ForeignKeyConstraint(
			['npc_id'], ['npcs.id'],
			name='fk_game_npc_knowledges_npc_id', ondelete='CASCADE',
		),
		sa.ForeignKeyConstraint(
			['created_by'], ['users.id'],
			name='fk_game_npc_knowledges_created_by', ondelete='CASCADE',
		),
		sa.PrimaryKeyConstraint('id'),
	)
	op.create_index(op.f('ix_game_npc_knowledges_game_id'), 'game_npc_knowledges', ['game_id'], unique=False)
	op.create_index(op.f('ix_game_npc_knowledges_npc_id'), 'game_npc_knowledges', ['npc_id'], unique=False)
	op.create_index(op.f('ix_game_npc_knowledges_created_by'), 'game_npc_knowledges', ['created_by'], unique=False)
	op.create_index(
		'ix_game_npc_knowledges_game_npc',
		'game_npc_knowledges',
		['game_id', 'npc_id'],
		unique=False,
	)


def downgrade() -> None:
	op.drop_index('ix_game_npc_knowledges_game_npc', table_name='game_npc_knowledges')
	op.drop_index(op.f('ix_game_npc_knowledges_created_by'), table_name='game_npc_knowledges')
	op.drop_index(op.f('ix_game_npc_knowledges_npc_id'), table_name='game_npc_knowledges')
	op.drop_index(op.f('ix_game_npc_knowledges_game_id'), table_name='game_npc_knowledges')
	op.drop_table('game_npc_knowledges')
	op.drop_constraint('ck_game_npc_behaviours_hearing_radius', 'game_npc_behaviours', type_='check')
	op.drop_column('game_npc_behaviours', 'hearing_radius')
