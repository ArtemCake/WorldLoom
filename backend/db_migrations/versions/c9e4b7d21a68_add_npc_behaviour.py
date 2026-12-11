"""add npc behaviour settings

Revision ID: c9e4b7d21a68
Revises: b1c8d4e6f702
Create Date: 2026-12-10 12:30:00.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

# revision identifiers, used by Alembic.
revision: str = 'c9e4b7d21a68'
down_revision: Union[str, Sequence[str], None] = 'b1c8d4e6f702'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
	"""Настройки и память поведения НПС (ТЗ §6.4, ПР-18).

	Одна строка на НПС внутри игры: переключение режимов не сбрасывает
	маршрут, цель и память. Восприятие не хранится — оно считается по сцене
	и радиусу зрения самого НПС, поэтому чужого зрения у него нет.
	"""
	op.create_table(
		'game_npc_behaviours',
		sa.Column('id', postgresql.UUID(as_uuid=True), nullable=False),
		sa.Column('game_id', postgresql.UUID(as_uuid=True), nullable=False),
		sa.Column('npc_id', postgresql.UUID(as_uuid=True), nullable=False),
		sa.Column('scene_id', postgresql.UUID(as_uuid=True), nullable=True),
		sa.Column('mode', sa.String(length=20), server_default='manual', nullable=False),
		sa.Column('profile', sa.String(length=20), server_default='idle', nullable=False),
		sa.Column('status', sa.String(length=20), server_default='waiting_master', nullable=False),
		sa.Column('perception_radius', sa.Integer(), server_default='6', nullable=False),
		sa.Column('route_json', postgresql.JSONB(astext_type=sa.Text()), server_default='[]', nullable=False),
		sa.Column('target_token_id', postgresql.UUID(as_uuid=True), nullable=True),
		sa.Column('last_known_json', postgresql.JSONB(astext_type=sa.Text()), nullable=True),
		sa.Column('last_decision_json', postgresql.JSONB(astext_type=sa.Text()), nullable=True),
		sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
		sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
		sa.CheckConstraint(
			"mode IN ('manual', 'automatic')",
			name='ck_game_npc_behaviours_mode',
		),
		sa.CheckConstraint(
			"profile IN ('idle', 'guard', 'patrol', 'follow')",
			name='ck_game_npc_behaviours_profile',
		),
		sa.CheckConstraint(
			"status IN ('active', 'target_lost', 'waiting_master')",
			name='ck_game_npc_behaviours_status',
		),
		sa.CheckConstraint(
			'perception_radius >= 0 AND perception_radius <= 60',
			name='ck_game_npc_behaviours_perception_radius',
		),
		sa.ForeignKeyConstraint(
			['game_id'], ['games.id'],
			name='fk_game_npc_behaviours_game_id', ondelete='CASCADE',
		),
		sa.ForeignKeyConstraint(
			['npc_id'], ['npcs.id'],
			name='fk_game_npc_behaviours_npc_id', ondelete='CASCADE',
		),
		sa.ForeignKeyConstraint(
			['scene_id'], ['game_scenes.id'],
			name='fk_game_npc_behaviours_scene_id', ondelete='SET NULL',
		),
		sa.ForeignKeyConstraint(
			['target_token_id'], ['scene_tokens.id'],
			name='fk_game_npc_behaviours_target_token_id', ondelete='SET NULL',
		),
		sa.PrimaryKeyConstraint('id'),
		sa.UniqueConstraint('game_id', 'npc_id', name='uq_game_npc_behaviours_game_npc'),
	)
	op.create_index(op.f('ix_game_npc_behaviours_game_id'), 'game_npc_behaviours', ['game_id'], unique=False)
	op.create_index(op.f('ix_game_npc_behaviours_npc_id'), 'game_npc_behaviours', ['npc_id'], unique=False)
	op.create_index(op.f('ix_game_npc_behaviours_scene_id'), 'game_npc_behaviours', ['scene_id'], unique=False)
	op.create_index(
		op.f('ix_game_npc_behaviours_target_token_id'),
		'game_npc_behaviours',
		['target_token_id'],
		unique=False,
	)


def downgrade() -> None:
	op.drop_index(op.f('ix_game_npc_behaviours_target_token_id'), table_name='game_npc_behaviours')
	op.drop_index(op.f('ix_game_npc_behaviours_scene_id'), table_name='game_npc_behaviours')
	op.drop_index(op.f('ix_game_npc_behaviours_npc_id'), table_name='game_npc_behaviours')
	op.drop_index(op.f('ix_game_npc_behaviours_game_id'), table_name='game_npc_behaviours')
	op.drop_table('game_npc_behaviours')
