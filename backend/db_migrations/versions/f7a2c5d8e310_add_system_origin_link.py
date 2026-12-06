"""add copy/derive origin link to game systems

Revision ID: f7a2c5d8e310
Revises: e6f3a8c1d942
Create Date: 2026-12-06 18:40:00.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

# revision identifiers, used by Alembic.
revision: str = 'f7a2c5d8e310'
down_revision: Union[str, Sequence[str], None] = 'e6f3a8c1d942'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Записать происхождение карточки: независимая копия или производная (§14.1).

    Связь обязана переживать закрытие и архивирование оригинала, поэтому
    поведением управляет не каскад, а RESTRICT: оригинал с производными
    удаляется только через разборчивый отказ сервиса удаления.
    """
    op.add_column(
        'game_systems',
        sa.Column('origin_system_id', postgresql.UUID(as_uuid=True), nullable=True),
    )
    op.add_column(
        'game_systems',
        sa.Column('origin_kind', sa.String(length=20), nullable=True),
    )
    op.create_index(
        'ix_game_systems_origin_system_id',
        'game_systems',
        ['origin_system_id'],
    )
    op.create_foreign_key(
        'fk_game_systems_origin_system_id',
        'game_systems',
        'game_systems',
        ['origin_system_id'],
        ['id'],
        ondelete='RESTRICT',
    )
    # Происхождение либо отсутствует совсем, либо задано парой: ссылка и вид.
    op.create_check_constraint(
        'ck_game_systems_origin',
        'game_systems',
        "(origin_system_id IS NULL AND origin_kind IS NULL) "
        "OR (origin_system_id IS NOT NULL AND origin_kind IN ('copy', 'derive'))",
    )
    # Копия самой себя означала бы цикл в связях происхождения.
    op.create_check_constraint(
        'ck_game_systems_origin_not_self',
        'game_systems',
        'origin_system_id IS NULL OR origin_system_id <> id',
    )


def downgrade() -> None:
    op.drop_constraint('ck_game_systems_origin_not_self', 'game_systems', type_='check')
    op.drop_constraint('ck_game_systems_origin', 'game_systems', type_='check')
    op.drop_constraint('fk_game_systems_origin_system_id', 'game_systems', type_='foreignkey')
    op.drop_index('ix_game_systems_origin_system_id', table_name='game_systems')
    op.drop_column('game_systems', 'origin_kind')
    op.drop_column('game_systems', 'origin_system_id')
