# backend/app/modules/game_systems/models/access.py

"""Объектные права доступа к игровым системам.

Модель: владелец (owner_id из GameSystem) + делегированные роли
(editor / viewer) для отдельных пользователей.
"""

from __future__ import annotations
from datetime import datetime
from uuid import UUID, uuid4

from sqlalchemy import Boolean, DateTime, ForeignKey, String, UniqueConstraint, text
from sqlalchemy.dialects.postgresql import UUID as PG_UUID
from sqlalchemy.orm import Mapped, mapped_column

from backend.app.infrastructure.database.base import Base


class GameSystemAccessGrant(Base):
    """Делегированная роль пользователя в игровой системе.

    Владелец определяется полем ``GameSystem.owner_id``.
    Делегированные роли (editor / viewer) задаются здесь.
    """

    __tablename__ = "game_system_access_grants"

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
    user_id: Mapped[UUID] = mapped_column(
        PG_UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    role: Mapped[str] = mapped_column(
        String(20),
        nullable=False,
        server_default="viewer",
    )
    granted_by: Mapped[UUID | None] = mapped_column(
        PG_UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="SET NULL"),
        nullable=True,
    )
    is_active: Mapped[bool] = mapped_column(
        Boolean,
        default=True,
        nullable=False,
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=text("now()"),
        nullable=False,
    )

    __table_args__ = (
        UniqueConstraint("system_id", "user_id", name="uq_system_access_grant_system_user"),
    )

    def __repr__(self) -> str:
        return f"<GameSystemAccessGrant(system_id={self.system_id!r}, user_id={self.user_id!r}, role={self.role!r})>"
