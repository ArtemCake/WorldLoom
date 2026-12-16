"""add effect turn counter

Revision ID: f2c8d3a4b615
Revises: e1b4c7d9a512
Create Date: 2026-12-13 14:00:00.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

# revision identifiers, used by Alembic.
revision: str = 'f2c8d3a4b615'
down_revision: Union[str, Sequence[str], None] = 'e1b4c7d9a512'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
	"""Счётчик прожитых ходов у экземпляра эффекта (ТЗ §6.4, ПР-17).

	Эффекты учитывают не только раунды, но и начало/конец конкретного хода.
	Счётчик нужен, чтобы событие хода двигало длительность в ходах и снимало
	истёкшее, не смешивая её с длительностью в раундах.
	"""
	op.add_column(
		'effect_instances',
		sa.Column('turns_elapsed', sa.Integer(), server_default='0', nullable=False),
	)
	op.create_check_constraint(
		'ck_effect_instances_turns_elapsed',
		'effect_instances',
		'turns_elapsed >= 0',
	)


def downgrade() -> None:
	op.drop_constraint('ck_effect_instances_turns_elapsed', 'effect_instances', type_='check')
	op.drop_column('effect_instances', 'turns_elapsed')
