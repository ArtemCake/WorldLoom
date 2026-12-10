# backend/app/modules/games/models/combat.py

"""Окна реакций боя (ТЗ §6.4, ПР-17).

ТЗ: «Реакция может приостанавливать действие до решения; ручная и
автоматическая подача выбираются мастером». Неоткрытое окно — это и есть
приостановка: очередь ходов не продвигается, пока мастер не решил окно.
Автоматическая подача окно не открывает — реакция закрывается в тот же
момент готовым решением, поэтому схема не хранит pending-окно в режиме
automatic.

Шкала времени сцены лежит рядом со сценой: ``maps.map_scene_models``.
"""

from __future__ import annotations
from datetime import datetime
from uuid import UUID, uuid4
from sqlalchemy import CheckConstraint, DateTime, ForeignKey, Index, String, Text, text
from sqlalchemy.dialects.postgresql import UUID as PG_UUID
from sqlalchemy.orm import Mapped, mapped_column
from backend.app.infrastructure.database.base import Base
from backend.app.modules.games.models.lobby import _identity_repr

#: Способы подачи реакции (ТЗ §6.4): вручную или автоматически.
REACTION_MODES = ("manual", "automatic")

#: Состояния окна реакции: pending — действие приостановлено.
REACTION_STATUSES = ("pending", "resolved", "declined", "cancelled")

#: Типы боевого порядка (ТЗ §6.4): последовательные ходы, групповые фазы,
#: одновременные заявки.
ORDER_MODES = ("sequential", "grouped", "simultaneous")


class CombatReactionWindow(Base):
    """Окно реакции: приостанавливает действие до решения мастера."""

    __tablename__ = "combat_reaction_windows"
    __table_args__ = (
        CheckConstraint(
            "mode IN ('manual', 'automatic')",
            name="ck_combat_reaction_windows_mode",
        ),
        CheckConstraint(
            "status IN ('pending', 'resolved', 'declined', 'cancelled')",
            name="ck_combat_reaction_windows_status",
        ),
        # Автоматическая подача не оставляет неоткрытого окна: реакция
        # закрывается готовым решением сразу при подаче.
        CheckConstraint(
            "mode <> 'automatic' OR status <> 'pending'",
            name="ck_combat_reaction_windows_automatic_closed",
        ),
        # Неоткрытое окно не имеет следов решения; закрытое обязано их иметь.
        CheckConstraint(
            "(status = 'pending' AND decided_at IS NULL AND decided_by IS NULL)"
            " OR (status <> 'pending' AND decided_at IS NOT NULL)",
            name="ck_combat_reaction_windows_decision",
        ),
        Index(
            "uq_combat_reaction_windows_pending",
            "session_id",
            unique=True,
            postgresql_where=text("status = 'pending'"),
        ),
    )

    id: Mapped[UUID] = mapped_column(
        PG_UUID(as_uuid=True), primary_key=True, default=uuid4,
    )
    session_id: Mapped[UUID] = mapped_column(
        PG_UUID(as_uuid=True),
        ForeignKey("sessions.id", ondelete="CASCADE"),
        nullable=False, index=True,
    )
    #: Имя участника очереди, чья реакция ожидается.
    reactor: Mapped[str] = mapped_column(String(100), nullable=False)
    #: Что вызвало реакцию: событие правил или действие другого участника.
    trigger: Mapped[str] = mapped_column(String(200), nullable=False)
    mode: Mapped[str] = mapped_column(
        String(20), default="manual", server_default="manual", nullable=False,
    )
    status: Mapped[str] = mapped_column(
        String(20), default="pending", server_default="pending", nullable=False,
    )
    decision: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_by: Mapped[UUID | None] = mapped_column(
        PG_UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="SET NULL"),
        nullable=True, index=True,
    )
    decided_by: Mapped[UUID | None] = mapped_column(
        PG_UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="SET NULL"),
        nullable=True, index=True,
    )
    decided_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True,
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=text("now()"), nullable=False,
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=text("now()"),
        onupdate=text("now()"), nullable=False,
    )

    def __repr__(self) -> str:
        return _identity_repr(self, label="CombatReactionWindow")
