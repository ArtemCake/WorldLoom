"""add master transfer with consent of the new master

Revision ID: b4e8a2c6d173
Revises: a3c7f1d90b42
Create Date: 2026-12-06 23:40:00.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

# revision identifiers, used by Alembic.
revision: str = 'b4e8a2c6d173'
down_revision: Union[str, Sequence[str], None] = 'a3c7f1d90b42'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Передача мастерства по согласию получателя (ТЗ §6.1).

    У игры ровно один действующий мастер, поэтому предложение живёт одно
    за раз и обязательно с согласием: без подтверждённого решения
    `games.master_id` не меняется. Срок нужен, чтобы забытое предложение не
    закрепляло мастерство задним числом.
    """
    op.create_table(
        'game_master_transfers',
        sa.Column('id', postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column('game_id', postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column('from_user_id', postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column('to_user_id', postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column('status', sa.String(length=20), server_default='pending', nullable=False),
        sa.Column('expires_at', sa.DateTime(timezone=True), nullable=False),
        sa.Column('decided_at', sa.DateTime(timezone=True), nullable=True),
        sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
        sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
        sa.CheckConstraint(
            "status IN ('pending', 'accepted', 'rejected', 'cancelled', 'expired')",
            name='ck_game_master_transfers_status',
        ),
        sa.CheckConstraint(
            'from_user_id <> to_user_id',
            name='ck_game_master_transfers_not_self',
        ),
        sa.CheckConstraint(
            "(status = 'pending' AND decided_at IS NULL)"
            " OR (status <> 'pending' AND decided_at IS NOT NULL)",
            name='ck_game_master_transfers_decision',
        ),
        sa.ForeignKeyConstraint(
            ['from_user_id'], ['users.id'],
            name='fk_game_master_transfers_from_user_id', ondelete='CASCADE',
        ),
        sa.ForeignKeyConstraint(
            ['game_id'], ['games.id'],
            name='fk_game_master_transfers_game_id', ondelete='CASCADE',
        ),
        sa.ForeignKeyConstraint(
            ['to_user_id'], ['users.id'],
            name='fk_game_master_transfers_to_user_id', ondelete='CASCADE',
        ),
        sa.PrimaryKeyConstraint('id'),
    )
    op.create_index(op.f('ix_game_master_transfers_from_user_id'), 'game_master_transfers', ['from_user_id'], unique=False)
    op.create_index(op.f('ix_game_master_transfers_game_id'), 'game_master_transfers', ['game_id'], unique=False)
    op.create_index(op.f('ix_game_master_transfers_to_user_id'), 'game_master_transfers', ['to_user_id'], unique=False)
    # Одно неоткрытое предложение на игру: у игры ровно один мастер.
    op.create_index(
        'uq_game_master_transfers_pending',
        'game_master_transfers',
        ['game_id'],
        unique=True,
        postgresql_where=sa.text("status = 'pending'"),
    )


def downgrade() -> None:
    op.drop_index('uq_game_master_transfers_pending', table_name='game_master_transfers')
    op.drop_index(op.f('ix_game_master_transfers_to_user_id'), table_name='game_master_transfers')
    op.drop_index(op.f('ix_game_master_transfers_game_id'), table_name='game_master_transfers')
    op.drop_index(op.f('ix_game_master_transfers_from_user_id'), table_name='game_master_transfers')
    op.drop_table('game_master_transfers')
