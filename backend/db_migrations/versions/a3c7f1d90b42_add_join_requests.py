"""add public join requests confirmed by the master

Revision ID: a3c7f1d90b42
Revises: f7a2c5d8e310
Create Date: 2026-12-06 21:30:00.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

# revision identifiers, used by Alembic.
revision: str = 'a3c7f1d90b42'
down_revision: Union[str, Sequence[str], None] = 'f7a2c5d8e310'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Заявка на вступление, которую подтверждает мастер (ТЗ §5).

    Отличие от приглашения — направление: заявку создаёт игрок, решение
    принимает мастер. Автор решения хранится вместе с датой, чтобы журнал
    показывал, кто допустил игрока. Допуск персонажа — отдельная операция,
    поэтому здесь она не выполняется.
    """
    op.create_table(
        'game_join_requests',
        sa.Column('id', postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column('game_id', postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column('user_id', postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column('status', sa.String(length=20), server_default='pending', nullable=False),
        sa.Column('message', sa.Text(), nullable=True),
        sa.Column('decided_by', postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column('decided_at', sa.DateTime(timezone=True), nullable=True),
        sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
        sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
        sa.CheckConstraint(
            "status IN ('pending', 'accepted', 'rejected', 'cancelled')",
            name='ck_game_join_requests_status',
        ),
        sa.CheckConstraint(
            "(status = 'pending' AND decided_at IS NULL)"
            " OR (status <> 'pending' AND decided_at IS NOT NULL)",
            name='ck_game_join_requests_decision',
        ),
        sa.ForeignKeyConstraint(
            ['decided_by'], ['users.id'],
            name='fk_game_join_requests_decided_by', ondelete='SET NULL',
        ),
        sa.ForeignKeyConstraint(
            ['game_id'], ['games.id'],
            name='fk_game_join_requests_game_id', ondelete='CASCADE',
        ),
        sa.ForeignKeyConstraint(
            ['user_id'], ['users.id'],
            name='fk_game_join_requests_user_id', ondelete='CASCADE',
        ),
        sa.PrimaryKeyConstraint('id'),
    )
    op.create_index(op.f('ix_game_join_requests_decided_by'), 'game_join_requests', ['decided_by'], unique=False)
    op.create_index(op.f('ix_game_join_requests_game_id'), 'game_join_requests', ['game_id'], unique=False)
    op.create_index(op.f('ix_game_join_requests_user_id'), 'game_join_requests', ['user_id'], unique=False)
    # Одна неотменённая заявка на пару игрок и игра: повтор нажатия не
    # плодит дубликаты, которые мастер решал бы по отдельности.
    op.create_index(
        'uq_game_join_requests_pending',
        'game_join_requests',
        ['game_id', 'user_id'],
        unique=True,
        postgresql_where=sa.text("status = 'pending'"),
    )


def downgrade() -> None:
    op.drop_index('uq_game_join_requests_pending', table_name='game_join_requests')
    op.drop_index(op.f('ix_game_join_requests_user_id'), table_name='game_join_requests')
    op.drop_index(op.f('ix_game_join_requests_game_id'), table_name='game_join_requests')
    op.drop_index(op.f('ix_game_join_requests_decided_by'), table_name='game_join_requests')
    op.drop_table('game_join_requests')
