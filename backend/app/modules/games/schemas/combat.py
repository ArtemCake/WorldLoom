# backend/app/modules/games/schemas/combat.py

"""Контракты окон реакций и типов боевого порядка (ТЗ §6.4, ПР-17).

Шкала времени сцены описана рядом со сценой: ``maps.scene_schemas``.
"""

from __future__ import annotations
from typing import Literal
from uuid import UUID
from pydantic import BaseModel, ConfigDict, Field, JsonValue, model_validator

OrderMode = Literal["sequential", "grouped", "simultaneous"]
ReactionMode = Literal["manual", "automatic"]


class ReactionWindowCreate(BaseModel):
    """Подача реакции: ручная ждёт решения, автоматическая несёт готовое."""

    model_config = ConfigDict(extra="forbid")

    reactor: str = Field(min_length=1, max_length=100)
    trigger: str = Field(min_length=1, max_length=200)
    mode: ReactionMode = "manual"
    decision: str | None = Field(default=None, max_length=500)

    @model_validator(mode="after")
    def match_mode_and_decision(self) -> "ReactionWindowCreate":
        if self.mode == "automatic" and self.decision is None:
            raise ValueError("Автоматическая подача обязана нести готовое решение")

        if self.mode == "manual" and self.decision is not None:
            raise ValueError("Ручная подача не может содержать решение до ответа мастера")

        return self


class ReactionDecision(BaseModel):
    """Решение мастера по неоткрытому окну реакции."""

    model_config = ConfigDict(extra="forbid")

    accepted: bool
    decision: str | None = Field(default=None, max_length=500)


class CombatantAdd(BaseModel):
    """Добавление участника в середину очереди без сброса текущего хода."""

    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)

    entry: dict[str, JsonValue]
    #: Позиция вставки; если не передана — в конец очереди.
    position: int | None = Field(default=None, ge=0, le=1000)


class TurnOrderReplace(BaseModel):
    """Замена порядка ходов мастером (вмешательство мастера по ТЗ §6.4)."""

    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)

    entries: list[dict[str, JsonValue]] = Field(min_length=1, max_length=1000)
