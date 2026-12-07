"""add temporary control of characters and NPCs

Revision ID: c5d9e3a7f284
Revises: b4e8a2c6d173
Create Date: 2026-12-06 21:30:00.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

# revision identifiers, used by Alembic.
revision: str = 'c5d9e3a7f284'
down_revision: Union[str, Sequence[str], None] = 'b4e8a2c6d173'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Временное управление персонажем или НПС (ТЗ §6.2).

    Мастер выдаёт доступ другому игроку на срок и может отозвать его.
    Владелец листа при этом не меняется: выдача только добавляет
    управляющего, а по истечении срока действуют обычные правила доступа.
    """
    op.create_table(
        'game_object_controls',
        sa.Column('id', postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column('game_id', postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column('sheet_id', postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column('granted_by_id', postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column('controller_id', postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column('status', sa.String(length=20), server_default='active', nullable=False),
        sa.Column('expires_at', sa.DateTime(timezone=True), nullable=False),
        sa.Column('ended_at', sa.DateTime(timezone=True), nullable=True),
        sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
        sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
        sa.CheckConstraint(
            "status IN ('active', 'revoked', 'expired')",
            name='ck_game_object_controls_status',
        ),
        sa.CheckConstraint(
            "(status = 'active' AND ended_at IS NULL)"
            " OR (status <> 'active' AND ended_at IS NOT NULL)",
            name='ck_game_object_controls_closure',
        ),
        sa.ForeignKeyConstraint(
            ['controller_id'], ['users.id'],
            name='fk_game_object_controls_controller_id', ondelete='CASCADE',
        ),
        sa.ForeignKeyConstraint(
            ['game_id'], ['games.id'],
            name='fk_game_object_controls_game_id', ondelete='CASCADE',
        ),
        sa.ForeignKeyConstraint(
            ['granted_by_id'], ['users.id'],
            name='fk_game_object_controls_granted_by_id', ondelete='CASCADE',
        ),
        sa.ForeignKeyConstraint(
            ['sheet_id'], ['character_sheets.id'],
            name='fk_game_object_controls_sheet_id', ondelete='CASCADE',
        ),
        sa.PrimaryKeyConstraint('id'),
    )
    op.create_index(op.f('ix_game_object_controls_controller_id'), 'game_object_controls', ['controller_id'], unique=False)
    op.create_index(op.f('ix_game_object_controls_game_id'), 'game_object_controls', ['game_id'], unique=False)
    op.create_index(op.f('ix_game_object_controls_granted_by_id'), 'game_object_controls', ['granted_by_id'], unique=False)
    op.create_index(op.f('ix_game_object_controls_sheet_id'), 'game_object_controls', ['sheet_id'], unique=False)
    # У объекта ровно один действующий управляющий (ТЗ §6.2).
    op.create_index(
        'uq_game_object_controls_active_sheet',
        'game_object_controls',
        ['sheet_id'],
        unique=True,
        postgresql_where=sa.text("status = 'active'"),
    )


def downgrade() -> None:
    op.drop_index('uq_game_object_controls_active_sheet', table_name='game_object_controls')
    op.drop_index(op.f('ix_game_object_controls_sheet_id'), table_name='game_object_controls')
    op.drop_index(op.f('ix_game_object_controls_granted_by_id'), table_name='game_object_controls')
    op.drop_index(op.f('ix_game_object_controls_game_id'), table_name='game_object_controls')
    op.drop_index(op.f('ix_game_object_controls_controller_id'), table_name='game_object_controls')
    op.drop_table('game_object_controls')
