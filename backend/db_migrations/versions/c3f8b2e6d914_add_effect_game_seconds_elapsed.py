"""add effect game time counter

Revision ID: c3f8b2e6d914
Revises: f2c8d3a4b615
Create Date: 2026-12-14 12:00:00.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

# revision identifiers, used by Alembic.
revision: str = 'c3f8b2e6d914'
down_revision: Union[str, Sequence[str], None] = 'f2c8d3a4b615'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
        """Счётчик прожитого игрового времени у экземпляра эффекта (ТЗ §6.4, ПР-17).

        Эффекты учитывают не только раунды и ходы, но и игровое время:
        длительность в секундах, минутах и часах двигает этот счётчик и
        снимает истёкшее. Хранится в секундах, чтобы единицы длительности
        переводились в одном месте.
        """
        op.add_column(
                'effect_instances',
                sa.Column('game_seconds_elapsed', sa.BigInteger(), server_default='0', nullable=False),
        )
        op.create_check_constraint(
                'ck_effect_instances_game_seconds_elapsed',
                'effect_instances',
                'game_seconds_elapsed >= 0',
        )


def downgrade() -> None:
        op.drop_constraint('ck_effect_instances_game_seconds_elapsed', 'effect_instances', type_='check')
        op.drop_column('effect_instances', 'game_seconds_elapsed')
