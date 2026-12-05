# backend/app/modules/game_systems/schemas/game_system_access.py

"""Схемы делегированных ролей и области видимости карточки."""

from __future__ import annotations
from datetime import datetime
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict


class GameSystemAccessGrantWrite(BaseModel):
	model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")

	role: Literal["editor", "viewer"]


class GameSystemVisibilityWrite(BaseModel):
	model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")

	visibility_scope: Literal["private", "limited", "public"]


class GameSystemAccessGrantRead(BaseModel):
	user_id: UUID
	role: str
	granted_by: UUID | None = None
	is_active: bool
	created_at: datetime


class GameSystemAccessRead(BaseModel):
	system_id: UUID
	owner_id: UUID | None = None
	visibility_scope: str
	actor_role: str | None = None
	can_delegate: bool = False
	grants: list[GameSystemAccessGrantRead] = []
