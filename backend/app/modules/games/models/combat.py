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
from sqlalchemy import CheckConstraint, DateTime, ForeignKey, Index, Integer, String, Text, text
from sqlalchemy.dialects.postgresql import JSONB, UUID as PG_UUID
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

#: События правил, запускающие бой (ТЗ §6.4): нападение и обнаружение после
#: провала скрытности.
COMBAT_EVENT_CODES = ("attack", "stealth_failed")

#: Состояния события правил: pending — ждёт подтверждения мастера, started —
#: мастер подтвердил состав и бой начат, declined — мастер отклонил,
#: cancelled — событие отменено до решения.
COMBAT_EVENT_STATUSES = ("pending", "started", "declined", "cancelled")

#: Исходы стороны, завершающие бой по правилам (ТЗ §6.4): нейтрализация,
#: сдача и побег стороны.
COMBAT_OUTCOME_CODES = ("neutralized", "surrender", "fled")

#: Состояния исхода стороны: pending — ждёт подтверждения мастера, applied —
#: мастер подтвердил и бой завершён, declined — мастер отклонил,
#: cancelled — исход отменён до решения.
COMBAT_OUTCOME_STATUSES = ("pending", "applied", "declined", "cancelled")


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


class CombatEvent(Base):
    """Событие правил, запускающее бой (ТЗ §6.4).

    Событие заявляет причину (нападение или обнаружение после провала
    скрытности) и может предложить состав. Бой начинается только после
    подтверждения состава мастером: событие в статусе ``pending`` ждёт
    решения, ``started`` — мастер подтвердил состав и очередь создана.
    """

    __tablename__ = "combat_events"
    __table_args__ = (
        CheckConstraint(
            "event_code IN ('attack', 'stealth_failed')",
            name="ck_combat_events_code",
        ),
        CheckConstraint(
            "status IN ('pending', 'started', 'declined', 'cancelled')",
            name="ck_combat_events_status",
        ),
        CheckConstraint(
            "order_mode IN ('sequential', 'grouped', 'simultaneous')",
            name="ck_combat_events_order_mode",
        ),
        CheckConstraint(
            "order_sort IN ('manual', 'initiative')",
            name="ck_combat_events_order_sort",
        ),
        CheckConstraint(
            "round_duration_seconds IS NULL OR round_duration_seconds BETWEEN 1 AND 86400",
            name="ck_combat_events_round_duration",
        ),
        CheckConstraint(
            "(status = 'pending' AND decided_at IS NULL AND decided_by IS NULL)"
            " OR (status <> 'pending' AND decided_at IS NOT NULL)",
            name="ck_combat_events_decision",
        ),
        # Одно событие правил ждёт подтверждения мастера: повторное заявление
        # той же сессии не должно плодить дубли.
        Index(
            "uq_combat_events_pending",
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
    #: Код события правил: attack — нападение, stealth_failed — обнаружение
    #: после провала скрытности.
    event_code: Mapped[str] = mapped_column(String(30), nullable=False)
    #: Пояснение события от заявителя (необязательно).
    note: Mapped[str | None] = mapped_column(String(500), nullable=True)
    #: Предложенный состав боя: список записей очереди, как их передал
    #: заявитель. Мастер подтверждает его или заменяет своим.
    proposed_order: Mapped[list[dict] | None] = mapped_column(JSONB, nullable=True)
    order_mode: Mapped[str] = mapped_column(
        String(20), default="sequential", server_default="sequential", nullable=False,
    )
    order_sort: Mapped[str] = mapped_column(
        String(20), default="manual", server_default="manual", nullable=False,
    )
    round_duration_seconds: Mapped[int | None] = mapped_column(Integer, nullable=True)
    status: Mapped[str] = mapped_column(
        String(20), default="pending", server_default="pending", nullable=False,
    )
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
        return _identity_repr(self, label="CombatEvent")


class CombatOutcome(Base):
    """Исход стороны, завершающий бой по правилам (ТЗ §6.4).

    Нейтрализация, сдача или побег стороны — повод завершить бой без
    ручного решения мастера по каждому участнику. Исход фиксирует сторону
    (имя участника или группу очереди), заявитель ждёт решения мастера;
    подтверждение применяет исход и завершает бой, отказ закрывает исход.
    """

    __tablename__ = "combat_outcomes"
    __table_args__ = (
        CheckConstraint(
            "outcome_code IN ('neutralized', 'surrender', 'fled')",
            name="ck_combat_outcomes_code",
        ),
        CheckConstraint(
            "status IN ('pending', 'applied', 'declined', 'cancelled')",
            name="ck_combat_outcomes_status",
        ),
        CheckConstraint(
            "(status = 'pending' AND decided_at IS NULL AND decided_by IS NULL)"
            " OR (status <> 'pending' AND decided_at IS NOT NULL)",
            name="ck_combat_outcomes_decision",
        ),
        # Один исход стороны ждёт подтверждения мастера: повторное заявление
        # той же сессии не должно плодить дубли.
        Index(
            "uq_combat_outcomes_pending",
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
    #: Сторона исхода: имя участника или группа очереди ходов.
    side_key: Mapped[str] = mapped_column(String(100), nullable=False)
    #: Код исхода: neutralized — нейтрализация, surrender — сдача,
    #: fled — побег стороны.
    outcome_code: Mapped[str] = mapped_column(String(20), nullable=False)
    #: Пояснение исхода от заявителя (необязательно).
    note: Mapped[str | None] = mapped_column(String(500), nullable=True)
    status: Mapped[str] = mapped_column(
        String(20), default="pending", server_default="pending", nullable=False,
    )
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
        return _identity_repr(self, label="CombatOutcome")
