# backend/app/modules/games/schemas/npc_behaviour.py

"""Контракты поведения НПС, его восприятия и шага автоматики (ТЗ §6.4)."""

from __future__ import annotations
from datetime import datetime
from typing import Literal
from uuid import UUID
from pydantic import BaseModel, ConfigDict, Field, model_validator

NpcMode = Literal["manual", "automatic"]
NpcProfile = Literal["idle", "guard", "patrol", "follow"]
NpcStatus = Literal["active", "target_lost", "waiting_master"]

MAX_ROUTE_POINTS = 100
MAX_HEARING_RADIUS = 60
MAX_KNOWLEDGE_TEXT = 2000
MAX_KNOWLEDGE_PER_NPC = 100


class RoutePoint(BaseModel):
	model_config = ConfigDict(extra="forbid")

	grid_x: int = Field(ge=-1_000_000, le=1_000_000)
	grid_y: int = Field(ge=-1_000_000, le=1_000_000)


class NpcBehaviourCreate(BaseModel):
	model_config = ConfigDict(extra="forbid")

	scene_id: UUID | None = None
	mode: NpcMode = "manual"
	profile: NpcProfile = "idle"
	perception_radius: int = Field(default=6, ge=0, le=60)
	hearing_radius: int = Field(default=0, ge=0, le=MAX_HEARING_RADIUS)
	route: list[RoutePoint] = Field(default_factory=list, max_length=MAX_ROUTE_POINTS)
	target_token_id: UUID | None = None

	@model_validator(mode="after")
	def unique_route_points(self) -> "NpcBehaviourCreate":
		seen = {(point.grid_x, point.grid_y) for point in self.route}

		if len(seen) != len(self.route):
			raise ValueError("В маршруте повторяются точки")

		return self


class NpcBehaviourUpdate(BaseModel):
	"""Изменение настроек без сброса: непереданные поля остаются как были."""

	model_config = ConfigDict(extra="forbid")

	scene_id: UUID | None = None
	mode: NpcMode | None = None
	profile: NpcProfile | None = None
	perception_radius: int | None = Field(default=None, ge=0, le=60)
	hearing_radius: int | None = Field(default=None, ge=0, le=MAX_HEARING_RADIUS)
	route: list[RoutePoint] | None = Field(default=None, max_length=MAX_ROUTE_POINTS)
	target_token_id: UUID | None = None
	#: Явно стереть текущую цель (target_token_id=None сам по себе неотличим
	#: от «поле не передано»).
	clear_target: bool = False

	@model_validator(mode="after")
	def consistent_fields(self) -> "NpcBehaviourUpdate":
		for name in ("mode", "profile", "perception_radius", "hearing_radius"):
			if name in self.model_fields_set and getattr(self, name) is None:
				raise ValueError(f"Поле {name} не может быть null")

		if self.clear_target and "target_token_id" in self.model_fields_set:
			raise ValueError("Нельзя одновременно задать и очистить цель")

		if self.route is not None:
			seen = {(point.grid_x, point.grid_y) for point in self.route}

			if len(seen) != len(self.route):
				raise ValueError("В маршруте повторяются точки")

		return self


class NpcBehaviourRead(BaseModel):
	model_config = ConfigDict(from_attributes=True, allow_inf_nan=False)

	id: UUID
	game_id: UUID
	npc_id: UUID
	scene_id: UUID | None
	mode: str
	profile: str
	status: str
	perception_radius: int
	hearing_radius: int
	route_json: list
	target_token_id: UUID | None
	last_known_json: dict | None
	last_decision_json: dict | None
	created_at: datetime
	updated_at: datetime


NpcSense = Literal["sight", "hearing"]


class NpcPerceivedToken(BaseModel):
	"""Только то, что НПС действительно воспринимает: без закрытых деталей.

	``sense`` отделяет зрение от слуха: услышанный токен сообщает лишь
	направление и дальность шума, а не состояние фишки.
	"""

	token_id: UUID
	display_name: str | None
	grid_x: int
	grid_y: int
	distance: int
	sense: NpcSense = "sight"


class NpcPerceptionRead(BaseModel):
	"""Снимок собственного восприятия НПС в его сцене."""

	available: bool
	reason: str | None = None
	scene_id: UUID | None = None
	npc_token_id: UUID | None = None
	radius: int = 0
	hearing_radius: int = 0
	tokens: list[NpcPerceivedToken] = Field(default_factory=list)


NpcKnowledgeKind = Literal["target_position", "note"]


class NpcKnowledgeCreate(BaseModel):
	"""Знание от мастера: раскрытая позиция цели или текстовая заметка."""

	model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

	kind: NpcKnowledgeKind
	target_token_id: UUID | None = None
	text: str | None = Field(default=None, max_length=MAX_KNOWLEDGE_TEXT)

	@model_validator(mode="after")
	def consistent_payload(self) -> "NpcKnowledgeCreate":
		if self.kind == "target_position":
			if self.target_token_id is None:
				raise ValueError("Для позиции цели нужен target_token_id")

			if self.text is not None:
				raise ValueError("Позиция цели не принимает текст")
		else:
			if not self.text:
				raise ValueError("Заметка не может быть пустой")

			if self.target_token_id is not None:
				raise ValueError("Заметка не принимает target_token_id")

		return self


class NpcKnowledgeRead(BaseModel):
	model_config = ConfigDict(from_attributes=True)

	id: UUID
	game_id: UUID
	npc_id: UUID
	source: str
	kind: str
	payload_json: dict
	created_by: UUID
	created_at: datetime


class NpcStepRead(BaseModel):
	"""Результат шага автоматики: состояние, решение и основа восприятия."""

	status: NpcStatus
	decision: dict
	perception: NpcPerceptionRead
	#: Сообщения мастера (заметки), которые НПС получает на шаге (ТЗ §6.4).
	messages: list[str] = Field(default_factory=list)
