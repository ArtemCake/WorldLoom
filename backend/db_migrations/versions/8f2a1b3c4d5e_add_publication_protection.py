"""add publication protection for rule books

Revision ID: 8f2a1b3c4d5e
Revises: 7c1e94ab20d5
Create Date: 2026-11-29 09:25:00.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

from backend.db_migrations import publication_protection

# revision identifiers, used by Alembic.
revision: str = '8f2a1b3c4d5e'
down_revision: Union[str, Sequence[str], None] = '7c1e94ab20d5'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Применить защиту опубликованных снимков статей и книг."""
    for statement in publication_protection.UPGRADE_SQL:
        op.execute(statement)


def downgrade() -> None:
    """Снять защиту опубликованных снимков статей и книг."""
    for statement in publication_protection.DOWNGRADE_SQL:
        op.execute(statement)
