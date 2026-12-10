# backend/app/modules/games/schemas/dice.py

"""Входные данные броска и чтение сохранённых результатов."""

from __future__ import annotations
from datetime import datetime
from typing import Literal
from uuid import UUID
from pydantic import BaseModel, ConfigDict, Field, field_validator


CheckAdvantage = Literal["normal", "advantage", "disadvantage"]


class DiceRollIn(BaseModel):
        model_config = ConfigDict(extra="forbid")

        formula: str = Field(min_length=1, max_length=100)
        is_gm_hidden: bool = False
        context_type: str | None = Field(default=None, max_length=50)
        context_target_id: UUID | None = None
        #: Ключ запроса: повтор с тем же ключом возвращает исход, а не бросок.
        request_id: UUID | None = None


class GameCheckIn(BaseModel):
	"""Проверка за игровым столом: бросок плюс модификатор из профиля.

	Модификатор не передаётся числом — только ссылки показателей листа,
	значение которых считает серверное ядро по закреплённой публикации.
	"""

	model_config = ConfigDict(extra="forbid")

	party_id: UUID
	dice: str = Field(default="1d20", min_length=1, max_length=100)
	modifiers: list[str] = Field(default_factory=list, max_length=16)
	advantage: CheckAdvantage = "normal"
	is_gm_hidden: bool = False
	context_type: str | None = Field(default=None, max_length=50)
	context_target_id: UUID | None = None

	@field_validator("modifiers")
	@classmethod
	def reject_duplicates(cls, value: list[str]) -> list[str]:
		if len(set(value)) != len(value):
			raise ValueError("Ссылки модификатора не должны повторяться")

		return value

class DiceRollRead(BaseModel):
        model_config = ConfigDict(from_attributes=True)

        id: UUID
        session_id: UUID | None
        roller_id: UUID | None
        npc_id: UUID | None
        party_id: UUID | None
        formula: str
        result_total: int
        individual_results: list[int]
        advantage: str | None
        is_gm_hidden: bool
        context_type: str | None
        context_target_id: UUID | None
        request_id: UUID | None
        created_at: datetime