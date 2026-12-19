# backend/app/modules/games/schemas/rollback.py

"""Контракты отката игровой сессии (ТЗ §8, ПР-24)."""

from __future__ import annotations
from datetime import datetime
from uuid import UUID
from pydantic import BaseModel, ConfigDict


class RollbackCreate(BaseModel):
	"""Откат сессии к состоянию перед выбранным действием."""

	model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

	#: Реплика — выбранное действие; мастер откатывает сессию к состоянию до неё.
	before_message_id: UUID


class GameRollbackRead(BaseModel):
	"""Факт отката: кто, когда и какую сессию откатил.

	Перечня отменённых действий здесь нет намеренно: ТЗ требует оставлять
	только факт отката.
	"""

	model_config = ConfigDict(from_attributes=True)

	id: UUID
	session_id: UUID
	actor_id: UUID | None
	created_at: datetime