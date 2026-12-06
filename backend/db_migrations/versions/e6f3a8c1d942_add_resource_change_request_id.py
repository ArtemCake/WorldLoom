"""add idempotency key to sheet resource changes

Revision ID: e6f3a8c1d942
Revises: d5b8c2a4f901
Create Date: 2026-12-06 11:30:00.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

# revision identifiers, used by Alembic.
revision: str = 'e6f3a8c1d942'
down_revision: Union[str, Sequence[str], None] = 'd5b8c2a4f901'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Добавить ключ идемпотентности команды в журнал причин (§15.2)."""
    op.add_column(
        'sheet_resource_changes',
        sa.Column('request_id', postgresql.UUID(as_uuid=True), nullable=True),
    )
    # Повтор одной команды не создаёт второго изменения показателя.
    # Индекс частичный: записей без ключа (init, limit) это не касается.
    op.create_index(
        'uq_sheet_resource_changes_request',
        'sheet_resource_changes',
        ['owner_key', 'request_id', 'code'],
        unique=True,
        postgresql_where=sa.text('request_id IS NOT NULL'),
    )


def downgrade() -> None:
    op.drop_index('uq_sheet_resource_changes_request', table_name='sheet_resource_changes')
    op.drop_column('sheet_resource_changes', 'request_id')
