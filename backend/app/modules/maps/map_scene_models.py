# backend/app/modules/maps/map_scene_models.py

"""Модели сцен на карте.

Сцена — отдельное состояние карты с независимыми токенами
и туманом войны. Одна основа карты (CampaignMap) используется
несколькими сценами.
"""

from __future__ import annotations
from datetime import datetime
from uuid import UUID, uuid4
from sqlalchemy import Boolean, DateTime, Float, ForeignKey, Integer, String, UniqueConstraint, inspect, text
from sqlalchemy.dialects.postgresql import ARRAY, JSONB, UUID as PG_UUID
from sqlalchemy.orm import Mapped, mapped_column, relationship
from backend.app.infrastructure.database.base import Base


class GameScene(Base):
	"""Сцена на карте кампании.

	Хранит независимое состояние: настройки тумана и активность.
	Токены и видимость гексов — в отдельных таблицах.
	"""

	__tablename__ = "game_scenes"

	id: Mapped[UUID] = mapped_column(
		PG_UUID(as_uuid=True), primary_key=True, default=uuid4,
	)
	game_id: Mapped[UUID] = mapped_column(
		PG_UUID(as_uuid=True),
		ForeignKey("games.id", ondelete="CASCADE"),
		nullable=False, index=True,
	)
	session_id: Mapped[UUID | None] = mapped_column(
		PG_UUID(as_uuid=True),
		ForeignKey("sessions.id", ondelete="SET NULL"),
		nullable=True, index=True,
	)
	map_id: Mapped[UUID] = mapped_column(
		PG_UUID(as_uuid=True),
		ForeignKey("campaign_maps.id", ondelete="CASCADE"),
		nullable=False, index=True,
	)
	title: Mapped[str] = mapped_column(String(255), nullable=False)
	is_active: Mapped[bool] = mapped_column(
		Boolean, default=False, nullable=False,
	)
	fog_settings_json: Mapped[dict] = mapped_column(
		JSONB, nullable=False, server_default="{}",
	)
	created_at: Mapped[datetime] = mapped_column(
		DateTime(timezone=True), server_default=text("now()"),
	)
	updated_at: Mapped[datetime] = mapped_column(
		DateTime(timezone=True), onupdate=text("now()"),
		server_default=text("now()"),
	)

	game: Mapped["Game"] = relationship("Game", back_populates="scenes")
	session: Mapped["Session | None"] = relationship("Session", back_populates="scenes")
	map: Mapped["CampaignMap"] = relationship("CampaignMap", back_populates="scenes")
	visibility: Mapped[list["SceneHexVisibility"]] = relationship(
		"SceneHexVisibility", back_populates="scene", cascade="all, delete-orphan",
	)
	tokens: Mapped[list["SceneToken"]] = relationship(
		"SceneToken", back_populates="scene", cascade="all, delete-orphan",
	)

	def __repr__(self) -> str:
		state = inspect(self)
		identifier = (
			state.identity[0]
			if state.identity is not None
			else state.dict.get("id")
		)
		return f"<GameScene(id={identifier!r})>"


class SceneHexVisibility(Base):
	"""Туман войны конкретной сцены на конкретном гексе."""

	__tablename__ = "scene_hex_visibility"

	__table_args__ = (
		UniqueConstraint(
			"scene_id", "hex_id", name="uq_scene_hex_visibility_scene_hex",
		),
	)

	id: Mapped[UUID] = mapped_column(
		PG_UUID(as_uuid=True), primary_key=True, default=uuid4,
	)
	scene_id: Mapped[UUID] = mapped_column(
		PG_UUID(as_uuid=True),
		ForeignKey("game_scenes.id", ondelete="CASCADE"),
		nullable=False, index=True,
	)
	hex_id: Mapped[UUID] = mapped_column(
		PG_UUID(as_uuid=True),
		ForeignKey("map_hexes.id", ondelete="CASCADE"),
		nullable=False, index=True,
	)
	is_visible_to_players: Mapped[bool] = mapped_column(
		Boolean, default=False, nullable=False,
	)
	explored_by_players: Mapped[bool] = mapped_column(
		Boolean, default=False, nullable=False,
	)
	created_at: Mapped[datetime] = mapped_column(
		DateTime(timezone=True), server_default=text("now()"),
	)
	updated_at: Mapped[datetime] = mapped_column(
		DateTime(timezone=True), onupdate=text("now()"),
		server_default=text("now()"),
	)

	scene: Mapped["GameScene"] = relationship("GameScene", back_populates="visibility")
	hex: Mapped["MapHex"] = relationship("MapHex")

	def __repr__(self) -> str:
		state = inspect(self)
		identifier = (
			state.identity[0]
			if state.identity is not None
			else state.dict.get("id")
		)
		return f"<SceneHexVisibility(id={identifier!r})>"


class SceneToken(Base):
	"""Фишка в контексте конкретной сцены."""

	__tablename__ = "scene_tokens"

	id: Mapped[UUID] = mapped_column(
		PG_UUID(as_uuid=True), primary_key=True, default=uuid4,
	)
	scene_id: Mapped[UUID] = mapped_column(
		PG_UUID(as_uuid=True),
		ForeignKey("game_scenes.id", ondelete="CASCADE"),
		nullable=False, index=True,
	)
	character_sheet_id: Mapped[UUID | None] = mapped_column(
		PG_UUID(as_uuid=True),
		ForeignKey("character_sheets.id", ondelete="SET NULL"),
		nullable=True, index=True,
	)
	npc_id: Mapped[UUID | None] = mapped_column(
		PG_UUID(as_uuid=True),
		ForeignKey("npcs.id", ondelete="SET NULL"),
		nullable=True, index=True,
	)
	owner_id: Mapped[UUID] = mapped_column(
		PG_UUID(as_uuid=True),
		ForeignKey("users.id", ondelete="CASCADE"),
		nullable=False, index=True,
	)
	image_url: Mapped[str] = mapped_column(String(1000), nullable=False)
	display_name: Mapped[str | None] = mapped_column(String(100), nullable=True)
	grid_x: Mapped[int] = mapped_column(Integer, nullable=False)
	grid_y: Mapped[int] = mapped_column(Integer, nullable=False)
	elevation: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
	rotation_deg: Mapped[float] = mapped_column(Float, default=0.0, nullable=False)
	hp_current: Mapped[int] = mapped_column(Integer, nullable=False)
	hp_max: Mapped[int] = mapped_column(Integer, nullable=False)
	conditions_json: Mapped[dict | None] = mapped_column(
		JSONB, nullable=True, server_default="{}",
	)
	is_visible_to_players: Mapped[bool] = mapped_column(
		Boolean, default=True, nullable=False,
	)
	controlled_by_ids: Mapped[list[UUID] | None] = mapped_column(
		ARRAY(PG_UUID(as_uuid=True)), nullable=True,
	)
	vision_radius_cells: Mapped[int] = mapped_column(
		Integer, default=6, nullable=False,
	)
	created_at: Mapped[datetime] = mapped_column(
		DateTime(timezone=True), server_default=text("now()"),
	)
	updated_at: Mapped[datetime] = mapped_column(
		DateTime(timezone=True), onupdate=text("now()"),
		server_default=text("now()"),
	)

	scene: Mapped["GameScene"] = relationship("GameScene", back_populates="tokens")
	character_sheet: Mapped["CharacterSheet | None"] = relationship("CharacterSheet")
	npc: Mapped["NPC | None"] = relationship("NPC")
	owner: Mapped["User"] = relationship("User")

	def __repr__(self) -> str:
		state = inspect(self)
		identifier = (
			state.identity[0]
			if state.identity is not None
			else state.dict.get("id")
		)
		return f"<SceneToken(id={identifier!r})>"
