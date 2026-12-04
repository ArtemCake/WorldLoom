"""restore missing FK game_systems.current_version_id

Revision ID: b7d4e9f2c310
Revises: 8f2a1b3c4d5e
Create Date: 2026-11-30 12:00:00.000000

"""
from typing import Sequence, Union

from alembic import op

# revision identifiers, used by Alembic.
revision: str = 'b7d4e9f2c310'
down_revision: Union[str, Sequence[str], None] = '8f2a1b3c4d5e'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Восстановить FK, объявленный в модели, но никогда не созданный в БД.

    В базовой миграции efacd4888d8b ограничение fk_game_systems_current_version
    было объявлено внутри op.create_table (Alembic такие FK не исполняет), а
    отдельного op.create_foreign_key не появилось. Сначала обнуляем ссылки на
    отсутствующие версии, затем создаём ограничение.
    """
    op.execute(
        """
        UPDATE game_systems AS gs
           SET current_version_id = NULL
         WHERE gs.current_version_id IS NOT NULL
           AND NOT EXISTS (
               SELECT 1 FROM game_system_versions AS v
                WHERE v.id = gs.current_version_id
           )
        """
    )
    op.create_foreign_key(
        "fk_game_systems_current_version",
        "game_systems",
        "game_system_versions",
        ["current_version_id"],
        ["id"],
        ondelete="SET NULL",
    )


def downgrade() -> None:
    """Снять ограничение (данные не восстанавливаются)."""
    op.drop_constraint(
        "fk_game_systems_current_version",
        "game_systems",
        type_="foreignkey",
    )
