# backend/app/modules/game_systems/schemas/rules/rule_checks.py

"""Контракты ручной пробы проверки.

Проба считает ровно то же, что и бросок за игровым столом: тот же профиль,
то же состояние и то же выражение (ТЗ §10). Отличие только в источнике
граней: в пробе они переданы явно, а результат ничего не сохраняет.
"""

from __future__ import annotations
from typing import Literal
from backend.app.modules.game_systems.schemas.game_rules import RulesModel, RulesProfile, SheetState
from backend.app.modules.game_systems.schemas.rules.rule_calculations import (AttributePreviewResult, CalculationStep, CalculationValue)


CheckAdvantage = Literal["normal", "advantage", "disadvantage"]


class CheckPreviewInput(RulesModel):
	"""Профиль, состояние и запрос проверки с явными гранями."""

	rules: RulesProfile
	state: SheetState

	dice: str
	modifiers: list[str] = []
	advantage: CheckAdvantage = "normal"

	#: Грани ручной пробы в порядке броска. Пусто — взять настоящие случайные.
	dice_values: list[CalculationValue] = []


class CheckModifierTermModel(RulesModel):
	"""Одно слагаемое модификатора: ссылка профиля и её значение."""

	source: str
	value: CalculationValue


class CheckRollModel(RulesModel):
	"""Один полный бросок выражения: грани и сумма до модификатора."""

	individual_results: list[CalculationValue]
	total: CalculationValue


class CheckPreviewResult(RulesModel):
	"""Разобранный итог проверки без каких-либо сохранённых данных."""

	formula: str
	advantage: CheckAdvantage
	rolls: list[CheckRollModel]
	selected_index: int
	individual_results: list[CalculationValue]
	dice_total: CalculationValue
	modifier_terms: list[CheckModifierTermModel]
	modifier_total: CalculationValue
	natural: CalculationValue | None
	total: CalculationValue
	steps: list[CalculationStep] = []
	preview: AttributePreviewResult | None = None
