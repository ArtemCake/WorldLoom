"""add round duration and effect round counter

Revision ID: e1b4c7d9a512
Revises: d8f2a5c1e947
Create Date: 2026-12-13 12:00:00.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

# revision identifiers, used by Alembic.
revision: str = 'e1b4c7d9a512'
down_revision: Union[str, Sequence[str], None] = 'd8f2a5c1e947'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
	"""Длительность раунда и счётчик прожитых раундов (ТЗ §6.4, ПР-17).

	Длительность раунда хранится у очереди конкретного боя: правила систем
	различаются, поэтому единой константы для всех игр нет, а мастер может
	скорректировать срок вручную. Счётчик раундов у экземпляра эффекта нужен,
	чтобы событие раунда двигало длительность и снимало истёкшее.
	"""
	op.add_column(
		'initiative_tracker',
		sa.Column('round_duration_seconds', sa.Integer(), nullable=True),
	)
	op.create_check_constraint(
		'ck_initiative_tracker_round_duration',
		'initiative_tracker',
		'round_duration_seconds IS NULL OR (round_duration_seconds > 0 AND round_duration_seconds <= 86400)',
	)
	op.add_column(
		'effect_instances',
		sa.Column('rounds_elapsed', sa.Integer(), server_default='0', nullable=False),
	)
	op.create_check_constraint(
		'ck_effect_instances_rounds_elapsed',
		'effect_instances',
		'rounds_elapsed >= 0',
	)


def downgrade() -> None:
	op.drop_constraint('ck_effect_instances_rounds_elapsed', 'effect_instances', type_='check')
	op.drop_column('effect_instances', 'rounds_elapsed')
	op.drop_constraint('ck_initiative_tracker_round_duration', 'initiative_tracker', type_='check')
	op.drop_column('initiative_tracker', 'round_duration_seconds')