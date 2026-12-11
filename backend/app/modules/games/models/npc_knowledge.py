# backend/app/modules/games/models/npc_knowledge.py

"""Знания и сообщения, которые НПС получает от мастера (ТЗ §6.4, ПР-18).

ТЗ: «НПС действует в рамках собственного зрения, слуха, памяти, сообщений и
знаний от мастера, не получает полного состояния игры».

Собственное восприятие (зрение, слух) сервис считает по сцене каждый раз.
Эта таблица хранит только то, что НПС сообщили извне: позицию цели, которую
мастер раскрыл, или текстовую заметку. Знание не расширяет восприятие: оно
лишь подсказывает, где искать, и попадает в память как «последняя известная
позиция» с явным источником.
"""

from __future__ import annotations
from datetime import datetime
from uuid import UUID, uuid4
from sqlalchemy import CheckConstraint, DateTime, ForeignKey, Index, String, text
from sqlalchemy.dialects.postgresql import JSONB, UUID as PG_UUID
from sqlalchemy.orm import Mapped, mapped_column
from backend.app.infrastructure.database.base import Base
from backend.app.modules.games.models.lobby import _identity_repr

#: Источник знания: мастер сообщил напрямую или передал сообщением.
NPC_KNOWLEDGE_SOURCES = ("master", "message")

#: Вид знания: позиция цели или текстовая заметка.
NPC_KNOWLEDGE_KINDS = ("target_position", "note")

#: Предел текста заметки и числа знаний на одного НПС.
NPC_KNOWLEDGE_MAX_TEXT = 2000
NPC_KNOWLEDGE_MAX_PER_NPC = 100


class GameNpcKnowledge(Base):
	"""Одно знание НПС: раскрытая позиция цели или заметка мастера."""

	__tablename__ = "game_npc_knowledges"
	__table_args__ = (
		CheckConstraint(
			"source IN ('master', 'message')",
			name="ck_game_npc_knowledges_source",
		),
		CheckConstraint(
			"kind IN ('target_position', 'note')",
			name="ck_game_npc_knowledges_kind",
		),
		Index("ix_game_npc_knowledges_game_npc", "game_id", "npc_id"),
	)

	id: Mapped[UUID] = mapped_column(
		PG_UUID(as_uuid=True), primary_key=True, default=uuid4,
	)
	game_id: Mapped[UUID] = mapped_column(
		PG_UUID(as_uuid=True),
		ForeignKey("games.id", ondelete="CASCADE"),
		nullable=False, index=True,
	)
	npc_id: Mapped[UUID] = mapped_column(
		PG_UUID(as_uuid=True),
		ForeignKey("npcs.id", ondelete="CASCADE"),
		nullable=False, index=True,
	)
	source: Mapped[str] = mapped_column(
		String(20), default="master", server_default="master", nullable=False,
	)
	kind: Mapped[str] = mapped_column(
		String(20), default="note", server_default="note", nullable=False,
	)
	#: Полезная нагрузка: {"grid_x", "grid_y", "scene_id", "token_id", "text"}.
	payload_json: Mapped[dict] = mapped_column(
		JSONB, nullable=False, server_default="{}",
	)
	#: Кто передал знание: журнал для разбора спорных решений.
	created_by: Mapped[UUID] = mapped_column(
		PG_UUID(as_uuid=True),
		ForeignKey("users.id", ondelete="CASCADE"),
		nullable=False, index=True,
	)
	created_at: Mapped[datetime] = mapped_column(
		DateTime(timezone=True), server_default=text("now()"), nullable=False,
	)

	def __repr__(self) -> str:
		return _identity_repr(self, label="GameNpcKnowledge")
