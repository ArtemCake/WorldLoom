"""add combat reactions, order modes and scene clocks

Revision ID: b1c8d4e6f702
Revises: a7d3f2c8e540
Create Date: 2026-12-09 15:10:00.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

# revision identifiers, used by Alembic.
revision: str = 'b1c8d4e6f702'
down_revision: Union[str, Sequence[str], None] = 'a7d3f2c8e540'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
	"""Реакции, типы боевого порядка и время сцены (ТЗ §6.4, ПР-17).

	Окно реакции приостанавливает действие до решения: неоткрытое окно
	блокирует продвижение очереди. Автоматическая подача закрывается сразу,
	поэтому схема запрещает pending в режиме automatic. Одно неоткрытое окно
	на сессию подтверждено частичным уникальным индексом.

	Шкала времени сцены хранится на сцену: время сцен независимо.
	"""
	op.add_column(
		'initiative_tracker',
		sa.Column('order_mode', sa.String(length=20), server_default='sequential', nullable=False),
	)
	op.create_check_constraint(
		'ck_initiative_tracker_order_mode',
		'initiative_tracker',
		"order_mode IN ('sequential', 'grouped', 'simultaneous')",
	)

	op.create_table(
		'combat_reaction_windows',
		sa.Column('id', postgresql.UUID(as_uuid=True), nullable=False),
		sa.Column('session_id', postgresql.UUID(as_uuid=True), nullable=False),
		sa.Column('reactor', sa.String(length=100), nullable=False),
		sa.Column('trigger', sa.String(length=200), nullable=False),
		sa.Column('mode', sa.String(length=20), server_default='manual', nullable=False),
		sa.Column('status', sa.String(length=20), server_default='pending', nullable=False),
		sa.Column('decision', sa.Text(), nullable=True),
		sa.Column('created_by', postgresql.UUID(as_uuid=True), nullable=True),
		sa.Column('decided_by', postgresql.UUID(as_uuid=True), nullable=True),
		sa.Column('decided_at', sa.DateTime(timezone=True), nullable=True),
		sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
		sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
		sa.CheckConstraint(
			"mode IN ('manual', 'automatic')",
			name='ck_combat_reaction_windows_mode',
		),
		sa.CheckConstraint(
			"status IN ('pending', 'resolved', 'declined', 'cancelled')",
			name='ck_combat_reaction_windows_status',
		),
		sa.CheckConstraint(
			"mode <> 'automatic' OR status <> 'pending'",
			name='ck_combat_reaction_windows_automatic_closed',
		),
		sa.CheckConstraint(
			"(status = 'pending' AND decided_at IS NULL AND decided_by IS NULL)"
			" OR (status <> 'pending' AND decided_at IS NOT NULL)",
			name='ck_combat_reaction_windows_decision',
		),
		sa.ForeignKeyConstraint(
			['session_id'], ['sessions.id'],
			name='fk_combat_reaction_windows_session_id', ondelete='CASCADE',
		),
		sa.ForeignKeyConstraint(
			['created_by'], ['users.id'],
			name='fk_combat_reaction_windows_created_by', ondelete='SET NULL',
		),
		sa.ForeignKeyConstraint(
			['decided_by'], ['users.id'],
			name='fk_combat_reaction_windows_decided_by', ondelete='SET NULL',
		),
		sa.PrimaryKeyConstraint('id'),
	)
	op.create_index(op.f('ix_combat_reaction_windows_session_id'), 'combat_reaction_windows', ['session_id'], unique=False)
	op.create_index(op.f('ix_combat_reaction_windows_created_by'), 'combat_reaction_windows', ['created_by'], unique=False)
	op.create_index(op.f('ix_combat_reaction_windows_decided_by'), 'combat_reaction_windows', ['decided_by'], unique=False)
	op.create_index(
		'uq_combat_reaction_windows_pending',
		'combat_reaction_windows',
		['session_id'],
		unique=True,
		postgresql_where=sa.text("status = 'pending'"),
	)

	op.create_table(
		'game_scene_clocks',
		sa.Column('scene_id', postgresql.UUID(as_uuid=True), nullable=False),
		sa.Column('elapsed_seconds', sa.BigInteger(), nullable=False),
		sa.Column('last_reason', sa.String(length=200), nullable=True),
		sa.Column('updated_by', postgresql.UUID(as_uuid=True), nullable=True),
		sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
		sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
		sa.CheckConstraint(
			'elapsed_seconds >= 0 AND elapsed_seconds <= 8640000000',
			name='ck_game_scene_clocks_elapsed',
		),
		sa.ForeignKeyConstraint(
			['scene_id'], ['game_scenes.id'],
			name='fk_game_scene_clocks_scene_id', ondelete='CASCADE',
		),
		sa.ForeignKeyConstraint(
			['updated_by'], ['users.id'],
			name='fk_game_scene_clocks_updated_by', ondelete='SET NULL',
		),
		sa.PrimaryKeyConstraint('scene_id'),
	)
	op.create_index(op.f('ix_game_scene_clocks_updated_by'), 'game_scene_clocks', ['updated_by'], unique=False)


def downgrade() -> None:
	op.drop_index(op.f('ix_game_scene_clocks_updated_by'), table_name='game_scene_clocks')
	op.drop_table('game_scene_clocks')
	op.drop_index('uq_combat_reaction_windows_pending', table_name='combat_reaction_windows')
	op.drop_index(op.f('ix_combat_reaction_windows_decided_by'), table_name='combat_reaction_windows')
	op.drop_index(op.f('ix_combat_reaction_windows_created_by'), table_name='combat_reaction_windows')
	op.drop_index(op.f('ix_combat_reaction_windows_session_id'), table_name='combat_reaction_windows')
	op.drop_table('combat_reaction_windows')
	op.drop_constraint('ck_initiative_tracker_order_mode', 'initiative_tracker', type_='check')
	op.drop_column('initiative_tracker', 'order_mode')