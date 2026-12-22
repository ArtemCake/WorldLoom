# backend/app/modules/game_systems/models/element_lock.py

"""Сессионные блокировки отдельных элементов черновика системы (ПР-07, ТЗ §4.1).

Редактор, открывший элемент (механику или текст) на правку, удерживает его
блокировку между транзакциями: владелец и срок удержания задаются явно.
Блокировка освобождается владельцем либо истекает по сроку (ОЭ-12). Это
отличается от транзакционной блокировки строки черновика, которая живёт
только время одной записи.
"""

from __future__ import annotations
from datetime import datetime
from uuid import UUID, uuid4

from sqlalchemy import DateTime, ForeignKey, String, UniqueConstraint, text
from sqlalchemy.dialects.postgresql import UUID as PG_UUID
from sqlalchemy.orm import Mapped, mapped_column

from backend.app.infrastructure.database.base import Base


class GameSystemElementLock(Base):
    """Блокировка одного элемента черновика игрового системы.

    Элемент — это либо ``mechanic`` (механика), либо ``text`` (текстовые
    правила). Уникальность пары «система + элемент» гарантирует, что элемент
    удерживает не более одного редактора одновременно.
    """

    __tablename__ = "game_system_element_locks"

    id: Mapped[UUID] = mapped_column(
        PG_UUID(as_uuid=True),
        primary_key=True,
        default=uuid4,
    )
    system_id: Mapped[UUID] = mapped_column(
        PG_UUID(as_uuid=True),
        ForeignKey("game_systems.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    element: Mapped[str] = mapped_column(
        String(20),
        nullable=False,
    )
    owner_id: Mapped[UUID] = mapped_column(
        PG_UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    acquired_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=text("now()"),
        nullable=False,
    )
    #: Момент, когда блокировка истекает, если владелец её не освободил.
    expires_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
    )

    __table_args__ = (
        UniqueConstraint("system_id", "element", name="uq_element_lock_system_element"),
    )

    def __repr__(self) -> str:
        return (
            f"<GameSystemElementLock(system_id={self.system_id!r}, "
            f"element={self.element!r}, owner_id={self.owner_id!r})>"
        )