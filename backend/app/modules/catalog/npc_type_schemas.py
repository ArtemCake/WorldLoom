# backend/app/modules/catalog/npc_type_schemas.py

"""Контракты каталога тегов NPC."""

from __future__ import annotations

from datetime import datetime
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, field_validator


class NPCTagCreate(BaseModel):
	model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

	name: str = Field(min_length=1, max_length=50)
	slug: str = Field(min_length=1, max_length=50, pattern=r"^[a-z0-9]+(?:[-_][a-z0-9]+)*$")
	description: str | None = None
	is_divine: bool = False
	threat_level: int | None = Field(default=None, ge=0, le=100)
	is_homebrew: bool = False
	visibility_scope: str = "private"


class NPCTagUpdate(BaseModel):
	model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

	name: str | None = Field(default=None, min_length=1, max_length=50)
	slug: str | None = Field(default=None, min_length=1, max_length=50, pattern=r"^[a-z0-9]+(?:[-_][a-z0-9]+)*$")
	description: str | None = None
	is_divine: bool | None = None
	threat_level: int | None = Field(default=None, ge=0, le=100)
	is_homebrew: bool | None = None
	visibility_scope: str | None = None
	is_active: bool | None = None

	@field_validator("name", "slug", "is_divine", "is_homebrew", "visibility_scope", "is_active", mode="before")
	@classmethod
	def reject_explicit_null(cls, value):
		if value is None:
			raise ValueError("Поле не может иметь значение null")
		return value


class NPCTagRead(BaseModel):
	model_config = ConfigDict(from_attributes=True)

	id: UUID
	system_id: UUID
	owner_id: UUID | None
	name: str
	slug: str
	description: str | None
	is_divine: bool
	threat_level: int | None
	is_homebrew: bool
	visibility_scope: str
	is_active: bool
	created_at: datetime
	updated_at: datetime
