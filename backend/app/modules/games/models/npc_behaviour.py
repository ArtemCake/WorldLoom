# backend/app/modules/games/models/npc_behaviour.py

"""Поведение НПС в игре (ТЗ §6.4, ПР-18).

ТЗ: «НПС создаётся внутри игры или копируется из шаблона с отдельным
состоянием. Ручной и автоматический режимы переключаются без сброса.
Поддержаны готовые и настраиваемые без кода профили, выбор цели, маршрута и
навыков, патрулирование, следование и реакция на обнаружение. НПС действует в
рамках собственного зрения, слуха, памяти, сообщений и знаний от мастера, не
получает полного состояния игры. Если основное действие невозможно,
применяется допустимое запасное поведение или ожидание мастера».

Отдельная строка на НПС внутри игры: переключение режима не сбрасывает
маршрут, цель и память. Восприятие не хранится: оно каждый раз считается по
сцене и радиусу зрения самого НПС, поэтому «чужого» зрения у него нет.
"""

from __future__ import annotations
from datetime import datetime
from uuid import UUID, uuid4
from sqlalchemy import CheckConstraint, DateTime, ForeignKey, Integer, String, UniqueConstraint, text
from sqlalchemy.dialects.postgresql import JSONB, UUID as PG_UUID
from sqlalchemy.orm import Mapped, mapped_column
from backend.app.infrastructure.database.base import Base
from backend.app.modules.games.models.lobby import _identity_repr

#: Режимы НПС: мастер ведёт вручную или автоматика по профилю.
NPC_MODES = ("manual", "automatic")

#: Готовые профили поведения без кода.
NPC_PROFILES = ("idle", "guard", "patrol", "follow")

#: Состояние автоматики: действует, потерял цель, ждёт мастера.
NPC_STATUSES = ("active", "target_lost", "waiting_master")

#: Предел радиуса зрения и слуха НПС в гексах.
NPC_MAX_PERCEPTION_RADIUS = 60


class GameNpcBehaviour(Base):
	"""Настройки и память поведения одного НПС в игре."""

	__tablename__ = "game_npc_behaviours"
	__table_args__ = (
		UniqueConstraint(
			"game_id", "npc_id",
			name="uq_game_npc_behaviours_game_npc",
		),
		CheckConstraint(
			"mode IN ('manual', 'automatic')",
			name="ck_game_npc_behaviours_mode",
		),
		CheckConstraint(
			"profile IN ('idle', 'guard', 'patrol', 'follow')",
			name="ck_game_npc_behaviours_profile",
		),
		CheckConstraint(
			"status IN ('active', 'target_lost', 'waiting_master')",
			name="ck_game_npc_behaviours_status",
		),
		CheckConstraint(
			f"perception_radius >= 0 AND perception_radius <= {NPC_MAX_PERCEPTION_RADIUS}",
			name="ck_game_npc_behaviours_perception_radius",
		),
		CheckConstraint(
			f"hearing_radius >= 0 AND hearing_radius <= {NPC_MAX_PERCEPTION_RADIUS}",
			name="ck_game_npc_behaviours_hearing_radius",
		),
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
	#: Сцена, в которой НПС находится сейчас. Без сцены автоматика не действует.
	scene_id: Mapped[UUID | None] = mapped_column(
		PG_UUID(as_uuid=True),
		ForeignKey("game_scenes.id", ondelete="SET NULL"),
		nullable=True, index=True,
	)
	mode: Mapped[str] = mapped_column(
		String(20), default="manual", server_default="manual", nullable=False,
	)
	profile: Mapped[str] = mapped_column(
		String(20), default="idle", server_default="idle", nullable=False,
	)
	status: Mapped[str] = mapped_column(
		String(20), default="waiting_master", server_default="waiting_master",
		nullable=False,
	)
	#: Радиус собственного зрения НПС в гексах.
	perception_radius: Mapped[int] = mapped_column(
		Integer, default=6, server_default="6", nullable=False,
	)
	#: Радиус слуха НПС в гексах. Слух не даёт зрения: он сообщает только
	#: факт шума по distant token, без его состояния (ТЗ §6.4).
	hearing_radius: Mapped[int] = mapped_column(
		Integer, default=0, server_default="0", nullable=False,
	)
	#: Маршрут патруля: список точек {"grid_x", "grid_y"}.
	route_json: Mapped[list] = mapped_column(
		JSONB, nullable=False, server_default="[]",
	)
	#: Текущая цель автоматики; утрата цели не стирает память.
	target_token_id: Mapped[UUID | None] = mapped_column(
		PG_UUID(as_uuid=True),
		ForeignKey("scene_tokens.id", ondelete="SET NULL"),
		nullable=True, index=True,
	)
	#: Последняя известная НПС позиция цели — его собственная память.
	last_known_json: Mapped[dict | None] = mapped_column(
		JSONB, nullable=True,
	)
	#: Последнее принятое решение автоматики: что и почему.
	last_decision_json: Mapped[dict | None] = mapped_column(
		JSONB, nullable=True,
	)
	created_at: Mapped[datetime] = mapped_column(
		DateTime(timezone=True), server_default=text("now()"), nullable=False,
	)
	updated_at: Mapped[datetime] = mapped_column(
		DateTime(timezone=True), server_default=text("now()"),
		onupdate=text("now()"), nullable=False,
	)

	def __repr__(self) -> str:
		return _identity_repr(self, label="GameNpcBehaviour")
