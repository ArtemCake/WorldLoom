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

#: Кто расставляет участников (ТЗ §6.4): ``manual`` — мастер перечисляет
#: порядок сам, ``initiative`` — сервер сортирует по убыванию инициативы.
OrderSort = Literal["manual", "initiative"]
ORDER_SORTS = ("manual", "initiative")

#: События правил, запускающие бой (ТЗ §6.4): нападение и обнаружение после
#: провала скрытности.
CombatEventCode = Literal["attack", "stealth_failed"]
CombatEventStatus = Literal["pending", "started", "declined", "cancelled"]

#: Исходы стороны, завершающие бой по правилам (ТЗ §6.4): нейтрализация,
#: сдача и побег стороны.
CombatOutcomeCode = Literal["neutralized", "surrender", "fled"]
CombatOutcomeStatus = Literal["pending", "applied", "declined", "cancelled"]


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


class ReactionConditionUpdate(BaseModel):
    """Смена действующего условия открытого окна реакции (ТЗ §15.2, ПР-52).

    Мастер меняет условие (триггер), вызвавшее реакцию, пока окно остаётся
    открытым: действие по-прежнему приостановлено до решения. Смена условия
    не создаёт нового окна и не затрагивает решение — повторная доставка
    команды не приводит к двойному расходу.
    """

    model_config = ConfigDict(extra="forbid")

    trigger: str = Field(min_length=1, max_length=200)


class CombatantAdd(BaseModel):
    """Добавление участника в середину очереди без сброса текущего хода."""

    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)

    entry: dict[str, JsonValue]
    #: Позиция вставки; если не передана — в конец очереди.
    position: int | None = Field(default=None, ge=0, le=1000)


class RoundDurationIn(BaseModel):
    """Длительность раунда: срок задаёт мастер, а не система по умолчанию.

    ТЗ §6.4: длительность раунда задаётся правилами, а мастер может вручную
    скорректировать срок. Предел 86400 секунд — сутки игрового времени.
    """

    model_config = ConfigDict(extra="forbid")

    seconds: int = Field(ge=1, le=86400)


class TurnOrderReplace(BaseModel):
    """Замена порядка ходов мастером (вмешательство мастера по ТЗ §6.4)."""

    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)

    entries: list[dict[str, JsonValue]] = Field(min_length=1, max_length=1000)


class CombatEventCreate(BaseModel):
    """Заявление события правил, запускающего бой (ТЗ §6.4).

    Событие лишь фиксирует причину и предлагает состав: бой начнётся после
    того, как мастер подтвердит состав.
    """

    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)

    event_code: CombatEventCode
    note: str | None = Field(default=None, max_length=500)
    order_mode: OrderMode = "sequential"
    order_sort: OrderSort = "manual"
    round_duration_seconds: int | None = Field(default=None, ge=1, le=86400)
    proposed_order: list[dict[str, JsonValue]] | None = Field(default=None, min_length=1, max_length=1000)


class CombatEventDecision(BaseModel):
    """Решение мастера по событию правил (ТЗ §6.4).

    Подтверждая событие, мастер подтверждает состав боя: если ``combatants``
    не передан, берётся состав, предложенный событием.
    """

    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)

    accepted: bool
    combatants: list[dict[str, JsonValue]] | None = Field(default=None, min_length=1, max_length=1000)
    order_mode: OrderMode | None = None
    order_sort: OrderSort | None = None
    round_duration_seconds: int | None = Field(default=None, ge=1, le=86400)


class CombatOutcomeCreate(BaseModel):
    """Заявление исхода стороны, завершающего бой по правилам (ТЗ §6.4).

    Сторона — имя участника или группа очереди ходов; исход применяет мастер.
    """

    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)

    side_key: str = Field(min_length=1, max_length=100)
    outcome_code: CombatOutcomeCode
    note: str | None = Field(default=None, max_length=500)


class CombatOutcomeDecision(BaseModel):
    """Решение мастера по исходу стороны: подтверждение завершает бой."""

    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)

    accepted: bool
