# backend/app/modules/catalog/npc_schemas.py

"""Контракты каталога NPC и тегов."""

from __future__ import annotations

from datetime import datetime
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, field_validator


VisibilityScope = str


class NPCTagBrief(BaseModel):
	"""Краткая информация о теге NPC (включена в NPCRead)."""
	model_config = ConfigDict(from_attributes=True)

	id: UUID
	name: str
	slug: str


class NPCCreate(BaseModel):
	model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

	name: str = Field(min_length=1, max_length=100)
	description: str | None = None
	level: int | None = Field(default=None, ge=0, le=999)
	alignment: str | None = Field(default=None, max_length=50)
	armor_class: int = Field(default=10, ge=0, le=1000)
	hit_points: int = Field(default=1, ge=0, le=100000)
	ability_scores: dict = Field(default_factory=dict)
	saves_json: dict | None = None
	skills_json: dict | None = None
	creature_template_id: UUID | None = None
	lore_entry_id: UUID | None = None
	is_homebrew: bool = False
	visibility_scope: VisibilityScope = "private"
	tag_ids: list[UUID] = Field(default_factory=list)


class NPCUpdate(BaseModel):
	model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

	name: str | None = Field(default=None, min_length=1, max_length=100)
	description: str | None = None
	level: int | None = Field(default=None, ge=0, le=999)
	alignment: str | None = Field(default=None, max_length=50)
	armor_class: int | None = Field(default=None, ge=0, le=1000)
	hit_points: int | None = Field(default=None, ge=0, le=100000)
	ability_scores: dict | None = None
	saves_json: dict | None = None
	skills_json: dict | None = None
	creature_template_id: UUID | None = None
	lore_entry_id: UUID | None = None
	is_homebrew: bool | None = None
	visibility_scope: VisibilityScope | None = None
	is_active: bool | None = None
	tag_ids: list[UUID] | None = None

	@field_validator("name", "armor_class", "hit_points", "is_homebrew", "visibility_scope", "is_active", mode="before")
	@classmethod
	def reject_explicit_null(cls, value):
		if value is None:
			raise ValueError("Поле не может иметь значение null")
		return value


class NPCRead(BaseModel):
	model_config = ConfigDict(from_attributes=True)

	id: UUID
	system_id: UUID
	owner_id: UUID | None
	name: str
	description: str | None
	level: int | None
	alignment: str | None
	armor_class: int
	hit_points: int
	ability_scores: dict
	saves_json: dict | None
	skills_json: dict | None
	creature_template_id: UUID | None
	lore_entry_id: UUID | None
	is_homebrew: bool
	visibility_scope: str
	is_active: bool
	created_at: datetime
	updated_at: datetime
	tags: list[NPCTagBrief] = Field(default_factory=list)
