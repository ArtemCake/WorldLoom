"""add message deletion kind and remover

Revision ID: b3d7e9a1c854
Revises: f4b9d6e0a532
Create Date: 2026-12-24 12:00:00.000000

Разделение удаления сообщения на своё (автором) и модерационное (мастером)
с фиксацией исполнителя (ПР-50, ТЗ §14.2): аудит административного удаления
различим по исполнителю и виду решения.
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

# revision identifiers, used by Alembic.
revision: str = 'b3d7e9a1c854'
down_revision: Union[str, Sequence[str], None] = 'f4b9d6e0a532'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Добавить вид удаления сообщения и исполнителя."""
    op.add_column(
        'messages',
        sa.Column('deleted_by_id', postgresql.UUID(as_uuid=True), nullable=True),
    )
    op.add_column(
        'messages',
        sa.Column('deletion_kind', sa.String(length=20), nullable=True),
    )
    op.create_index(
        op.f('ix_messages_deleted_by_id'),
        'messages',
        ['deleted_by_id'],
        unique=False,
    )
    op.create_foreign_key(
        'fk_messages_deleted_by_id_users',
        'messages',
        'users',
        ['deleted_by_id'],
        ['id'],
        ondelete='SET NULL',
    )
    # Вид удаления либо отсутствует (сообщение не удалено), либо один из двух.
    op.create_check_constraint(
        'ck_messages_deletion_kind',
        'messages',
        "deletion_kind IS NULL OR deletion_kind IN ('author', 'moderation')",
    )


def downgrade() -> None:
    """Удалить вид удаления сообщения и исполнителя."""
    op.drop_constraint('ck_messages_deletion_kind', 'messages', type_='check')
    op.drop_constraint('fk_messages_deleted_by_id_users', 'messages', type_='foreignkey')
    op.drop_index(op.f('ix_messages_deleted_by_id'), table_name='messages')
    op.drop_column('messages', 'deletion_kind')
    op.drop_column('messages', 'deleted_by_id')
