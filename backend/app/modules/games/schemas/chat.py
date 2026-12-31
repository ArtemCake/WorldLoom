# backend/app/modules/games/schemas/chat.py

"""Контракты каналов и сообщений игрового чата."""

from __future__ import annotations

from datetime import datetime
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field


ChatType = Literal["global", "scene", "private"]


class ChatCreate(BaseModel):
	model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

	name: str = Field(min_length=1, max_length=100)
	chat_type: ChatType = "global"
	is_global: bool = True


class ChatRead(BaseModel):
	model_config = ConfigDict(from_attributes=True)

	id: UUID
	session_id: UUID
	name: str
	chat_type: ChatType
	is_global: bool
	created_at: datetime


class MessageCreate(BaseModel):
	model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

	content: str = Field(min_length=1, max_length=10000)
	dice_roll_id: UUID | None = None
	npc_id: UUID | None = None
	is_from_npc: bool = False


class MessageEdit(BaseModel):
	model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

	content: str = Field(min_length=1, max_length=10000)


class MessageRead(BaseModel):
	model_config = ConfigDict(from_attributes=True)

	id: UUID
	chat_id: UUID
	sender_id: UUID | None
	npc_id: UUID | None
	content: str
	dice_roll_id: UUID | None
	edited_at: datetime | None
	deleted_for_players: bool
	# Вид удаления и исполнитель: своё убирает автор, чужое — мастер как
	# модерация. Поля заполнены только у удалённых сообщений.
	deleted_by_id: UUID | None
	deletion_kind: Literal["author", "moderation"] | None
	created_at: datetime

