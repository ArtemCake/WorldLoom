"""add dice roll request key for idempotent repeats

Revision ID: d6a1f4b8c295
Revises: c5d9e3a7f284
Create Date: 2026-12-07 01:20:00.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

# revision identifiers, used by Alembic.
revision: str = 'd6a1f4b8c295'
down_revision: Union[str, Sequence[str], None] = 'c5d9e3a7f284'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Ключ запроса броска: повтор доставки не создаёт новый бросок (ТЗ §6.3).

    Частичный уникальный индекс по ``(session_id, roller_id, request_id)``
    блокирует дубль даже в обход сервиса, а NULL-ключ оставляет обычные
    броски без ограничений.
    """
    op.add_column(
        'dice_rolls',
        sa.Column('request_id', postgresql.UUID(as_uuid=True), nullable=True),
    )
    op.create_index(
        op.f('ix_dice_rolls_request_id'),
        'dice_rolls',
        ['request_id'],
        unique=False,
    )
    op.create_index(
        'uq_dice_rolls_request',
        'dice_rolls',
        ['session_id', 'roller_id', 'request_id'],
        unique=True,
        postgresql_where=sa.text('request_id IS NOT NULL'),
    )


def downgrade() -> None:
    op.drop_index('uq_dice_rolls_request', table_name='dice_rolls')
    op.drop_index(op.f('ix_dice_rolls_request_id'), table_name='dice_rolls')
    op.drop_column('dice_rolls', 'request_id')
