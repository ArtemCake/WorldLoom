"""add between-session sheet proposals

Revision ID: a7d3f2c8e540
Revises: d6a1f4b8c295
Create Date: 2026-12-09 11:20:00.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

# revision identifiers, used by Alembic.
revision: str = 'a7d3f2c8e540'
down_revision: Union[str, Sequence[str], None] = 'd6a1f4b8c295'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Межсессионные предложения изменений листа (ТЗ §6.1, ПР-12).

    Игрок подаёт изменения отдельным набором с предпросмотром, мастер
    принимает или отклоняет набор целиком либо частично. Набор живёт в
    отдельной таблице, чтобы отмена при начале следующей сессии не
    затронула переносимые игровые запросы (заявки, передачу мастерства).
    """
    op.create_table(
        'game_sheet_proposals',
        sa.Column('id', postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column('game_id', postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column('sheet_id', postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column('author_id', postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column('status', sa.String(length=20), server_default='pending', nullable=False),
        sa.Column('message', sa.Text(), nullable=True),
        sa.Column('base_revision', sa.Integer(), nullable=False),
        sa.Column('preview_json', postgresql.JSONB(none_as_null=True, astext_type=sa.Text()), nullable=False),
        sa.Column('decided_by', postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column('decided_at', sa.DateTime(timezone=True), nullable=True),
        sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
        sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
        sa.CheckConstraint(
            "status IN ('pending', 'accepted', 'partially_accepted', 'rejected', 'cancelled')",
            name='ck_game_sheet_proposals_status',
        ),
        sa.CheckConstraint(
            "(status = 'pending' AND decided_at IS NULL)"
            " OR (status <> 'pending' AND decided_at IS NOT NULL)",
            name='ck_game_sheet_proposals_decision',
        ),
        sa.ForeignKeyConstraint(
            ['author_id'], ['users.id'],
            name='fk_game_sheet_proposals_author_id', ondelete='CASCADE',
        ),
        sa.ForeignKeyConstraint(
            ['decided_by'], ['users.id'],
            name='fk_game_sheet_proposals_decided_by', ondelete='SET NULL',
        ),
        sa.ForeignKeyConstraint(
            ['game_id'], ['games.id'],
            name='fk_game_sheet_proposals_game_id', ondelete='CASCADE',
        ),
        sa.ForeignKeyConstraint(
            ['sheet_id'], ['character_sheets.id'],
            name='fk_game_sheet_proposals_sheet_id', ondelete='CASCADE',
        ),
        sa.PrimaryKeyConstraint('id'),
    )
    op.create_index(op.f('ix_game_sheet_proposals_author_id'), 'game_sheet_proposals', ['author_id'], unique=False)
    op.create_index(op.f('ix_game_sheet_proposals_decided_by'), 'game_sheet_proposals', ['decided_by'], unique=False)
    op.create_index(op.f('ix_game_sheet_proposals_game_id'), 'game_sheet_proposals', ['game_id'], unique=False)
    op.create_index(op.f('ix_game_sheet_proposals_sheet_id'), 'game_sheet_proposals', ['sheet_id'], unique=False)
    # Один неоткрытый набор на автора и лист: правки подаются набором.
    op.create_index(
        'uq_game_sheet_proposals_pending',
        'game_sheet_proposals',
        ['game_id', 'sheet_id', 'author_id'],
        unique=True,
        postgresql_where=sa.text("status = 'pending'"),
    )

    op.create_table(
        'game_sheet_proposal_items',
        sa.Column('id', postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column('proposal_id', postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column('attribute_code', sa.String(length=64), nullable=False),
        sa.Column('proposed_value', sa.Integer(), nullable=False),
        sa.Column('status', sa.String(length=20), server_default='pending', nullable=False),
        sa.Column('decided_at', sa.DateTime(timezone=True), nullable=True),
        sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
        sa.CheckConstraint(
            "status IN ('pending', 'accepted', 'rejected')",
            name='ck_game_sheet_proposal_items_status',
        ),
        sa.ForeignKeyConstraint(
            ['proposal_id'], ['game_sheet_proposals.id'],
            name='fk_game_sheet_proposal_items_proposal_id', ondelete='CASCADE',
        ),
        sa.PrimaryKeyConstraint('id'),
    )
    op.create_index(op.f('ix_game_sheet_proposal_items_proposal_id'), 'game_sheet_proposal_items', ['proposal_id'], unique=False)
    # Одно изменение на показатель внутри набора: иначе частичное решение
    # не определяет, какое из двух значений принято.
    op.create_index(
        'uq_game_sheet_proposal_items_code',
        'game_sheet_proposal_items',
        ['proposal_id', 'attribute_code'],
        unique=True,
    )


def downgrade() -> None:
    op.drop_index('uq_game_sheet_proposal_items_code', table_name='game_sheet_proposal_items')
    op.drop_index(op.f('ix_game_sheet_proposal_items_proposal_id'), table_name='game_sheet_proposal_items')
    op.drop_table('game_sheet_proposal_items')
    op.drop_index('uq_game_sheet_proposals_pending', table_name='game_sheet_proposals')
    op.drop_index(op.f('ix_game_sheet_proposals_decided_by'), table_name='game_sheet_proposals')
    op.drop_index(op.f('ix_game_sheet_proposals_sheet_id'), table_name='game_sheet_proposals')
    op.drop_index(op.f('ix_game_sheet_proposals_game_id'), table_name='game_sheet_proposals')
    op.drop_index(op.f('ix_game_sheet_proposals_author_id'), table_name='game_sheet_proposals')
    op.drop_table('game_sheet_proposals')
