"""add user achievements and reputation

Revision ID: c7e9a1b3d5f2
Revises: b3d7e9a1c854
Create Date: 2027-01-01 12:00:00.000000

Достижения и репутация (пробел №3 аудита). Каталог достижений задаётся в коде,
в БД хранится прогресс пользователя и момент получения; репутация — накопительный
показатель, начисляемый за полученные достижения.
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

# revision identifiers, used by Alembic.
revision: str = 'c7e9a1b3d5f2'
down_revision: Union[str, Sequence[str], None] = 'b3d7e9a1c854'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Создать таблицу прогресса достижений и поле репутации пользователя."""
    op.create_table(
        'user_achievements',
        sa.Column('id', sa.UUID(), nullable=False),
        sa.Column('user_id', sa.UUID(), nullable=False),
        sa.Column('achievement_code', sa.String(length=64), nullable=False),
        sa.Column('progress', sa.Integer(), server_default='0', nullable=False),
        sa.Column('is_completed', sa.Boolean(), server_default=sa.false(), nullable=False),
        sa.Column('completed_at', sa.DateTime(timezone=True), nullable=True),
        sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
        sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
        sa.ForeignKeyConstraint(['user_id'], ['users.id'], ondelete='CASCADE'),
        sa.PrimaryKeyConstraint('id'),
        sa.UniqueConstraint('user_id', 'achievement_code', name='uq_user_achievement'),
    )
    op.create_index(op.f('ix_user_achievements_user_id'), 'user_achievements', ['user_id'], unique=False)
    op.create_check_constraint(
        'ck_user_achievement_progress_non_negative',
        'user_achievements',
        'progress >= 0',
    )

    op.add_column(
        'users',
        sa.Column('reputation', sa.Integer(), server_default='0', nullable=False),
    )
    op.create_check_constraint(
        'ck_users_reputation_non_negative',
        'users',
        'reputation >= 0',
    )


def downgrade() -> None:
    """Удалить таблицу достижений и поле репутации."""
    op.drop_constraint('ck_users_reputation_non_negative', 'users', type_='check')
    op.drop_column('users', 'reputation')
    op.drop_constraint('ck_user_achievement_progress_non_negative', 'user_achievements', type_='check')
    op.drop_index(op.f('ix_user_achievements_user_id'), table_name='user_achievements')
    op.drop_table('user_achievements')