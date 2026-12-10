# backend/app/modules/maps/scene_schemas.py

"""Контракты сцен на карте."""

from __future__ import annotations

from datetime import datetime
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field


class SceneCreate(BaseModel):
	model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

	# map_id берётся из пути: тело не должно позволять создать сцену на чужой карте.
	session_id: UUID | None = None
	title: str = Field(min_length=1, max_length=255)
	fog_settings_json: dict = Field(default_factory=dict)


class SceneUpdate(BaseModel):
	model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

	title: str | None = Field(default=None, min_length=1, max_length=255)
	session_id: UUID | None = None
	fog_settings_json: dict | None = None
	is_active: bool | None = None


class SceneRead(BaseModel):
	model_config = ConfigDict(from_attributes=True)

	id: UUID
	game_id: UUID
	session_id: UUID | None
	map_id: UUID
	title: str
	is_active: bool
	fog_settings_json: dict
	created_at: datetime
	updated_at: datetime


class SceneHexVisibilityRead(BaseModel):
	model_config = ConfigDict(from_attributes=True)

	id: UUID
	scene_id: UUID
	hex_id: UUID
	is_visible_to_players: bool
	explored_by_players: bool


class SceneHexVisibilityUpdate(BaseModel):
	model_config = ConfigDict(extra="forbid")

	is_visible_to_players: bool
	explored_by_players: bool = False


class SceneTokenCreate(BaseModel):
	model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

	character_sheet_id: UUID | None = None
	npc_id: UUID | None = None
	image_url: str = Field(min_length=1, max_length=1000)
	display_name: str | None = Field(default=None, max_length=100)
	grid_x: int
	grid_y: int
	elevation: int = 0
	hp_current: int = Field(default=1, ge=0, le=1000000)
	hp_max: int = Field(default=1, ge=0, le=1000000)
	is_visible_to_players: bool = True
	controlled_by_ids: list[UUID] | None = None
	vision_radius_cells: int = Field(default=6, ge=0, le=100)


class SceneTokenUpdate(BaseModel):
	model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

	grid_x: int | None = None
	grid_y: int | None = None
	elevation: int | None = None
	rotation_deg: float | None = None
	hp_current: int | None = Field(default=None, ge=0, le=1000000)
	hp_max: int | None = Field(default=None, ge=0, le=1000000)
	is_visible_to_players: bool | None = None
	conditions_json: dict | None = None
	vision_radius_cells: int | None = Field(default=None, ge=0, le=100)


class SceneTokenRead(BaseModel):
	model_config = ConfigDict(from_attributes=True)

	id: UUID
	scene_id: UUID
	character_sheet_id: UUID | None
	npc_id: UUID | None
	owner_id: UUID
	image_url: str
	display_name: str | None
	grid_x: int
	grid_y: int
	elevation: int
	rotation_deg: float
	hp_current: int
	hp_max: int
	conditions_json: dict | None
	is_visible_to_players: bool
	controlled_by_ids: list[UUID] | None
	vision_radius_cells: int
	created_at: datetime
	updated_at: datetime


#: Один шаг продвижения шкалы — не больше игровых суток.
SCENE_CLOCK_MAX_ADVANCE_SECONDS = 86_400
SCENE_CLOCK_MAX_SECONDS = 8_640_000_000


class SceneClockRead(BaseModel):
	"""Снимок шкалы времени сцены.

	``elapsed_seconds`` есть всегда: у сцены без записи шкалы время равно нулю,
	поэтому GET не создаёт строк.
	"""

	model_config = ConfigDict(from_attributes=True)

	scene_id: UUID
	elapsed_seconds: int
	last_reason: str | None
	updated_by: UUID | None
	updated_at: datetime | None


class SceneClockAdvance(BaseModel):
	"""Сдвиг шкалы на длительность действия (ТЗ §6.4, вне боя)."""

	model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

	seconds: int = Field(gt=0, le=SCENE_CLOCK_MAX_ADVANCE_SECONDS)
	reason: str | None = Field(default=None, max_length=200)


class SceneClockSet(BaseModel):
	"""Ручная коррекция шкалы мастером: абсолютное значение."""

	model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

	elapsed_seconds: int = Field(ge=0, le=SCENE_CLOCK_MAX_SECONDS)
	reason: str | None = Field(default=None, max_length=200)
