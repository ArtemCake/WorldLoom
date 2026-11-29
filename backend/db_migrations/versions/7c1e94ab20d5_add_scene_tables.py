"""add scene tables

Revision ID: 7c1e94ab20d5
Revises: efacd4888d8b
Create Date: 2026-11-29 09:10:00.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

# revision identifiers, used by Alembic.
revision: str = '7c1e94ab20d5'
down_revision: Union[str, Sequence[str], None] = 'efacd4888d8b'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Добавить сцены карты: состояние тумана, видимость гексов и фишки."""
    op.create_table(
        'game_scenes',
        sa.Column('id', sa.UUID(), nullable=False),
        sa.Column('game_id', sa.UUID(), nullable=False),
        sa.Column('session_id', sa.UUID(), nullable=True),
        sa.Column('map_id', sa.UUID(), nullable=False),
        sa.Column('title', sa.String(length=255), nullable=False),
        sa.Column('is_active', sa.Boolean(), nullable=False),
        sa.Column('fog_settings_json', postgresql.JSONB(astext_type=sa.Text()), server_default='{}', nullable=False),
        sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
        sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
        sa.ForeignKeyConstraint(['game_id'], ['games.id'], ondelete='CASCADE'),
        sa.ForeignKeyConstraint(['map_id'], ['campaign_maps.id'], ondelete='CASCADE'),
        sa.ForeignKeyConstraint(['session_id'], ['sessions.id'], ondelete='SET NULL'),
        sa.PrimaryKeyConstraint('id'),
    )
    op.create_index(op.f('ix_game_scenes_game_id'), 'game_scenes', ['game_id'], unique=False)
    op.create_index(op.f('ix_game_scenes_map_id'), 'game_scenes', ['map_id'], unique=False)
    op.create_index(op.f('ix_game_scenes_session_id'), 'game_scenes', ['session_id'], unique=False)

    op.create_table(
        'scene_hex_visibility',
        sa.Column('id', sa.UUID(), nullable=False),
        sa.Column('scene_id', sa.UUID(), nullable=False),
        sa.Column('hex_id', sa.UUID(), nullable=False),
        sa.Column('is_visible_to_players', sa.Boolean(), nullable=False),
        sa.Column('explored_by_players', sa.Boolean(), nullable=False),
        sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
        sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
        sa.ForeignKeyConstraint(['hex_id'], ['map_hexes.id'], ondelete='CASCADE'),
        sa.ForeignKeyConstraint(['scene_id'], ['game_scenes.id'], ondelete='CASCADE'),
        sa.PrimaryKeyConstraint('id'),
        sa.UniqueConstraint('scene_id', 'hex_id', name='uq_scene_hex_visibility_scene_hex'),
    )
    op.create_index(op.f('ix_scene_hex_visibility_hex_id'), 'scene_hex_visibility', ['hex_id'], unique=False)
    op.create_index(op.f('ix_scene_hex_visibility_scene_id'), 'scene_hex_visibility', ['scene_id'], unique=False)

    op.create_table(
        'scene_tokens',
        sa.Column('id', sa.UUID(), nullable=False),
        sa.Column('scene_id', sa.UUID(), nullable=False),
        sa.Column('character_sheet_id', sa.UUID(), nullable=True),
        sa.Column('npc_id', sa.UUID(), nullable=True),
        sa.Column('owner_id', sa.UUID(), nullable=False),
        sa.Column('image_url', sa.String(length=1000), nullable=False),
        sa.Column('display_name', sa.String(length=100), nullable=True),
        sa.Column('grid_x', sa.Integer(), nullable=False),
        sa.Column('grid_y', sa.Integer(), nullable=False),
        sa.Column('elevation', sa.Integer(), nullable=False),
        sa.Column('rotation_deg', sa.Float(), nullable=False),
        sa.Column('hp_current', sa.Integer(), nullable=False),
        sa.Column('hp_max', sa.Integer(), nullable=False),
        sa.Column('conditions_json', postgresql.JSONB(astext_type=sa.Text()), server_default='{}', nullable=True),
        sa.Column('is_visible_to_players', sa.Boolean(), nullable=False),
        sa.Column('controlled_by_ids', postgresql.ARRAY(sa.UUID()), nullable=True),
        sa.Column('vision_radius_cells', sa.Integer(), nullable=False),
        sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
        sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
        sa.ForeignKeyConstraint(['character_sheet_id'], ['character_sheets.id'], ondelete='SET NULL'),
        sa.ForeignKeyConstraint(['npc_id'], ['npcs.id'], ondelete='SET NULL'),
        sa.ForeignKeyConstraint(['owner_id'], ['users.id'], ondelete='CASCADE'),
        sa.ForeignKeyConstraint(['scene_id'], ['game_scenes.id'], ondelete='CASCADE'),
        sa.PrimaryKeyConstraint('id'),
    )
    op.create_index(op.f('ix_scene_tokens_character_sheet_id'), 'scene_tokens', ['character_sheet_id'], unique=False)
    op.create_index(op.f('ix_scene_tokens_npc_id'), 'scene_tokens', ['npc_id'], unique=False)
    op.create_index(op.f('ix_scene_tokens_owner_id'), 'scene_tokens', ['owner_id'], unique=False)
    op.create_index(op.f('ix_scene_tokens_scene_id'), 'scene_tokens', ['scene_id'], unique=False)


def downgrade() -> None:
    """Удалить таблицы сцен."""
    op.drop_index(op.f('ix_scene_tokens_scene_id'), table_name='scene_tokens')
    op.drop_index(op.f('ix_scene_tokens_owner_id'), table_name='scene_tokens')
    op.drop_index(op.f('ix_scene_tokens_npc_id'), table_name='scene_tokens')
    op.drop_index(op.f('ix_scene_tokens_character_sheet_id'), table_name='scene_tokens')
    op.drop_table('scene_tokens')

    op.drop_index(op.f('ix_scene_hex_visibility_scene_id'), table_name='scene_hex_visibility')
    op.drop_index(op.f('ix_scene_hex_visibility_hex_id'), table_name='scene_hex_visibility')
    op.drop_table('scene_hex_visibility')

    op.drop_index(op.f('ix_game_scenes_session_id'), table_name='game_scenes')
    op.drop_index(op.f('ix_game_scenes_map_id'), table_name='game_scenes')
    op.drop_index(op.f('ix_game_scenes_game_id'), table_name='game_scenes')
    op.drop_table('game_scenes')
