# backend/app/modules/worlds/models/world.py

"""Мир — отдельная сущность для лора и связанных материалов окружения.

ТЗ §2: «Мир — лор и связанные материалы окружения; описательный закон сам по
себе не исполняется». ТЗ §5: несколько игр могут использовать один мир;
наличие мира независимо от формата кампании.

``system_id`` связывает мир с игровой системой, чьими определениями он
пользуется (НПС, монстры, заклинания). Пустое значение означает мир без
привязки к системе — он совместим с любой игрой. Привязка нужна, чтобы
каталог фильтровал миры по системе и чтобы игра могла обнаружить
несовместимый мир (ТЗ §5: «При несовместимом мире интерфейс предлагает
изменить или снять фильтр»).
"""

from __future__ import annotations
from datetime import datetime
from uuid import UUID, uuid4

from sqlalchemy import Boolean, CheckConstraint, DateTime, ForeignKey, String, Text, UniqueConstraint, inspect, text
from sqlalchemy.dialects.postgresql import UUID as PG_UUID
from sqlalchemy.orm import Mapped, mapped_column

from backend.app.infrastructure.database.base import Base


class World(Base):
	"""Карточка игрового мира."""

	__tablename__ = "worlds"
	__table_args__ = (
		UniqueConstraint("name", name="uq_worlds_name"),
		UniqueConstraint("slug", name="uq_worlds_slug"),
		CheckConstraint(
			"visibility_scope IN ('private', 'limited', 'public')",
			name="ck_worlds_visibility_scope",
		),
	)

	id: Mapped[UUID] = mapped_column(
		PG_UUID(as_uuid=True),
		primary_key=True,
		default=uuid4,
	)
	name: Mapped[str] = mapped_column(
		String(100),
		nullable=False,
	)
	slug: Mapped[str] = mapped_column(
		String(100),
		nullable=False,
	)
	description: Mapped[str | None] = mapped_column(
		Text,
		nullable=True,
	)
	system_id: Mapped[UUID | None] = mapped_column(
		PG_UUID(as_uuid=True),
		ForeignKey("game_systems.id", ondelete="RESTRICT"),
		nullable=True,
		index=True,
	)
	owner_id: Mapped[UUID | None] = mapped_column(
		PG_UUID(as_uuid=True),
		ForeignKey("users.id", ondelete="SET NULL"),
		nullable=True,
		index=True,
	)
	visibility_scope: Mapped[str] = mapped_column(
		String(50),
		nullable=False,
		server_default="private",
	)
	is_active: Mapped[bool] = mapped_column(
		Boolean,
		default=True,
		nullable=False,
	)
	created_at: Mapped[datetime] = mapped_column(
		DateTime(timezone=True),
		server_default=text("now()"),
	)
	updated_at: Mapped[datetime] = mapped_column(
		DateTime(timezone=True),
		onupdate=text("now()"),
		server_default=text("now()"),
	)

	def __repr__(self) -> str:
		state = inspect(self)
		identifier = state.identity[0] if state.identity is not None else state.dict.get("id")
		return f"<World(id={identifier!r})>"
