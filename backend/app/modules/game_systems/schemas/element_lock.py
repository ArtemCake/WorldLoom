# backend/app/modules/game_systems/schemas/element_lock.py

"""Схемы сессионных блокировок элементов черновика системы (ПР-07)."""

from __future__ import annotations
from datetime import datetime
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field


class GameSystemElementLockAcquire(BaseModel):
	"""Запрос на захват или продление блокировки элемента.

	``hold_seconds`` задаёт срок удержания; без него действует срок по
	умолчанию. Ограничения проверяются сервисом.
	"""

	model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")

	hold_seconds: int | None = Field(default=None, ge=1)


class GameSystemElementLockRead(BaseModel):
	"""Состояние блокировки элемента: владелец и срок удержания."""

	system_id: UUID
	element: str
	owner_id: UUID
	acquired_at: datetime
	expires_at: datetime