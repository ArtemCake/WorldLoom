# backend/app/modules/worlds/schemas.py

"""Входные данные и представления игровых миров."""

from __future__ import annotations
from datetime import datetime
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator


VisibilityScope = Literal["private", "limited", "public"]


class WorldCreate(BaseModel):
	model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")

	name: str = Field(min_length=1, max_length=100)
	slug: str = Field(min_length=1, max_length=100, pattern=r"^[a-z0-9]+(?:[-_][a-z0-9]+)*$")
	description: str | None = None
	system_id: UUID | None = None
	visibility_scope: VisibilityScope = "private"

	@field_validator("description", mode="before")
	@classmethod
	def blank_description_to_none(cls, value: object) -> object:
		if isinstance(value, str) and not value.strip():
			return None

		return value


class WorldUpdate(BaseModel):
	model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")

	name: str | None = Field(default=None, min_length=1, max_length=100)
	slug: str | None = Field(default=None, min_length=1, max_length=100, pattern=r"^[a-z0-9]+(?:[-_][a-z0-9]+)*$")
	description: str | None = None
	visibility_scope: VisibilityScope | None = None
	system_id: UUID | None = None
	clear_system: bool = False

	@model_validator(mode="after")
	def reject_required_nulls(self) -> WorldUpdate:
		for name in ("name", "slug", "visibility_scope"):
			if name in self.model_fields_set and getattr(self, name) is None:
				raise ValueError(f"Поле {name} не может быть null")

		if self.clear_system and self.system_id is not None:
			raise ValueError("Нельзя одновременно задать систему и снять привязку")

		return self


class WorldRead(BaseModel):
	model_config = ConfigDict(from_attributes=True)

	id: UUID
	name: str
	slug: str
	description: str | None
	system_id: UUID | None
	owner_id: UUID | None
	visibility_scope: str
	is_active: bool
	created_at: datetime
	updated_at: datetime
