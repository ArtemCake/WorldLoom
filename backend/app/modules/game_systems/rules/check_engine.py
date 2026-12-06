# backend/app/modules/game_systems/rules/check_engine.py

"""Единый серверный исполнитель проверок: бросок костей и модификатор из профиля.

Модуль — часть вычислительного ядра наравне с ``formula_engine`` и
``rules_engine``: он не обращается к БД, не проверяет права, ничего не
сохраняет и не выбирает источник случайности сам.

Один и тот же вызов ``resolve_check`` обслуживает ручную пробу,
предпросмотр и бросок за игровым столом (ТЗ §10: «переиспользовать одно
вычислительное ядро для ручных проб, предпросмотра и игры; различать
контекст и побочные эффекты»). Различие контекстов остаётся вызывающему
слою: он решает, брать ли настоящие кости и фиксировать ли результат.

Модификатор берётся не из ввода клиента, а из того же расчёта профиля,
который выполняет предпросмотр: вызывающий код передаёт ссылку вида
``stat.perception`` или ``attribute.strength``, а значение получает
``evaluate_sheet_state``. Поэтому проба автора и бросок игрока с одинаковым
профилем, состоянием и гранями дают одинаковый итог.
"""

from __future__ import annotations
from collections.abc import Callable, Sequence
from dataclasses import dataclass
import re

from backend.app.modules.game_systems.rules.dice_engine import (DiceExpression, DiceResult, InvalidDiceExpression)
from backend.app.modules.game_systems.rules.formula_engine import bounded
from backend.app.modules.game_systems.rules.rules_engine import evaluate_sheet_state
from backend.app.modules.game_systems.schemas.game_rules import RulesProfile, SheetState
from backend.app.modules.game_systems.schemas.rules.rule_calculations import (AttributePreviewResult, CalculationStep)


#: Бросок проверки по умолчанию: одна дваадцатигранная.
DEFAULT_CHECK_DICE = "1d20"

ADVANTAGE_NORMAL = "normal"
ADVANTAGE_UP = "advantage"
ADVANTAGE_DOWN = "disadvantage"

ADVANTAGE_MODES: frozenset[str] = frozenset({ADVANTAGE_NORMAL, ADVANTAGE_UP, ADVANTAGE_DOWN})

#: Сколько ссылок на показатели складывается в один модификатор.
MAX_CHECK_MODIFIERS = 16

#: Потолок явных граней ручной пробы: выше числа костей выражения всё равно не уйти.
MAX_CHECK_DICE_COUNT = 200

_REFERENCE_PATTERN = re.compile(r"^(attribute|stat)\.[a-z][a-z0-9_]{0,39}$")


class CheckResolutionError(ValueError):
	"""Проверку нельзя вычислить: неверная ссылка, бросок или режим."""


@dataclass(frozen=True)
class CheckRequest:
	"""Что бросить и какие показатели профиля сложить с броском."""

	dice: str = DEFAULT_CHECK_DICE
	modifiers: tuple[str, ...] = ()
	advantage: str = ADVANTAGE_NORMAL

	@classmethod
	def build(cls, *, dice: str | None = None, modifiers: Sequence[str] | None = None,
	        advantage: str | None = None) -> CheckRequest:
		"""Собрать и проверить запрос без доступа к данным.

		Выражение разбирается сразу: запрос пробы или игры отклоняется до
		любых обращений к БД, а не на самом броске.
		"""
		expression = (dice if dice is not None else DEFAULT_CHECK_DICE).strip().lower()

		if not 1 <= len(expression) <= 100:
			raise CheckResolutionError("Длина выражения броска должна быть от 1 до 100 символов")

		try:
			parsed = DiceExpression.parse(expression)
		except InvalidDiceExpression as error:
			raise CheckResolutionError(str(error)) from error

		refs = tuple(modifiers or ())

		if len(refs) > MAX_CHECK_MODIFIERS:
			raise CheckResolutionError(f"Модификатор проверки поддерживает до {MAX_CHECK_MODIFIERS} ссылок")

		for reference in refs:
			if not isinstance(reference, str) or not _REFERENCE_PATTERN.fullmatch(reference):
				raise CheckResolutionError(
					"Ссылка модификатора должна быть вида attribute.<код> или stat.<код>"
				)

		if len(set(refs)) != len(refs):
			raise CheckResolutionError("Ссылки модификатора не должны повторяться")

		mode = advantage if advantage is not None else ADVANTAGE_NORMAL

		if mode not in ADVANTAGE_MODES:
			raise CheckResolutionError("Недопустимый режим броска проверки")

		return cls(dice=parsed.formula, modifiers=refs, advantage=mode)


@dataclass(frozen=True)
class CheckOutcome:
	"""Разобранный итог проверки: грани, модификатор и сумма по частям.

	``formula`` — выражение, которое реально бросалось, без модификатора:
	его вызывающий слой сохраняет как есть, а модификатор хранит отдельно,
	чтобы историю нельзя было переписать задним числом.
	"""

	formula: str
	advantage: str
	rolls: tuple[DiceResult, ...]
	selected_index: int
	individual_results: tuple[int, ...]
	dice_total: int
	modifier_terms: tuple[tuple[str, int], ...]
	modifier_total: int
	natural: int | None
	total: int
	preview: AttributePreviewResult | None = None
	steps: tuple[CalculationStep, ...] = ()

	@property
	def modifier(self) -> int:
		return self.modifier_total

	@property
	def resolved_formula(self) -> str:
		"""Выражение вместе с применённым модификатором, например ``1d20+3``."""
		if self.modifier_total == 0:
			return self.formula

		sign = "+" if self.modifier_total > 0 else "-"
		return f"{self.formula}{sign}{abs(self.modifier_total)}"


def _single_die_term(expression: DiceExpression) -> bool:
	"""Можно ли применять к выражению режим преимущества.

	Преимущество и помеха сравнивают два полных броска, поэтому осмысленны
	только там, где исход зависит от одной кости: одна группа из одной кости
	без выбора; постоянные слагаемые допустимы.
	"""
	dice_terms = tuple(term for term in expression.terms if term.count)

	if len(dice_terms) != 1:
		return False

	term = dice_terms[0]

	return term.count == 1 and term.selection is None


def _natural_value(expression: DiceExpression, result: DiceResult) -> int | None:
	"""Грань на одной кости броска, если выражение — ровно одна кость.

	Нужно для критических исходов: считается по кости, а не по сумме.
	"""
	if not _single_die_term(expression):
		return None

	return result.individual_results[0] if len(result.individual_results) == 1 else None


def _resolve_modifier(context: dict[str, int], references: tuple[str, ...]) -> tuple[tuple[str, int], ...]:
	"""Превратить ссылки профиля в слагаемые модификатора."""
	terms: list[tuple[str, int]] = []

	for reference in references:
		if reference not in context:
			raise CheckResolutionError(f"Проверка ссылается на недоступный показатель: {reference}")

		terms.append((reference, bounded(context[reference])))

	return tuple(terms)


class FixedRolls:
	"""Генератор граней для ручной пробы: значения заданы явно и по порядку.

	Грани передаются как на игральной кости (от 1), а исполнитель ядра
	получает смещённое значение. Лишние или недостающие грани — ошибка, а не
	молчаливое округление: проба обязана воспроизводиться точно.
	"""

	__slots__ = ("_queue",)

	def __init__(self, values: Sequence[int]) -> None:
		if len(values) > MAX_CHECK_DICE_COUNT:
			raise CheckResolutionError("Слишком много граней для одной пробы")

		self._queue = list(values)

	def __call__(self, sides: int) -> int:
		if not self._queue:
			raise CheckResolutionError("Для пробы передано меньше граней, чем требует бросок")

		value = self._queue.pop(0)

		if type(value) is not int or not 1 <= value <= sides:
			raise CheckResolutionError(f"Значение грани должно быть от 1 до {sides}")

		return value - 1

	def assert_exhausted(self) -> None:
		"""Убедиться, что проба использовала все переданные грани."""
		if self._queue:
			raise CheckResolutionError("Для пробы передано больше граней, чем требует бросок")


def resolve_check(profile: RulesProfile, state: SheetState, request: CheckRequest, *,
        randbelow: Callable[[int], int] | None = None, include_steps: bool = False) -> CheckOutcome:
	"""Вычислить проверку по закреплённому профилю и состоянию листа.

	Чистая функция: тот же профиль, то же состояние и те же грани дают тот
	же итог в пробе, в предпросмотре и за игровым столом. ``randbelow``
	позволяет пробе задать грани явно; без него бросок берёт настоящие
	случайные значения. Результат ничего не сохраняет.
	"""
	profile = RulesProfile.model_validate(profile)
	state = SheetState.model_validate(state)

	if not isinstance(request, CheckRequest):
		raise CheckResolutionError("Требуется запрос проверки")

	try:
		expression = DiceExpression.parse(request.dice)
	except InvalidDiceExpression as error:
		raise CheckResolutionError(str(error)) from error

	preview = evaluate_sheet_state(profile, state)

	context: dict[str, int] = {f"attribute.{code}": value for code, value in preview.attributes.items()}
	context.update({f"stat.{code}": value for code, value in preview.derived.items()})

	terms = _resolve_modifier(context, request.modifiers)
	modifier_total = bounded(sum(value for _, value in terms)) if terms else 0

	if request.advantage != ADVANTAGE_NORMAL and not _single_die_term(expression):
		raise CheckResolutionError(
			"Преимущество и помеха применимы только к броску из одной кости"
		)

	rolls = (expression.roll(randbelow),)

	if request.advantage != ADVANTAGE_NORMAL:
		rolls = (rolls[0], expression.roll(randbelow))

		if request.advantage == ADVANTAGE_UP:
			selected = 0 if rolls[0].result_total >= rolls[1].result_total else 1
		else:
			selected = 0 if rolls[0].result_total <= rolls[1].result_total else 1
	else:
		selected = 0

	chosen = rolls[selected]
	total = bounded(chosen.result_total + modifier_total)

	return CheckOutcome(
		formula=expression.formula,
		advantage=request.advantage,
		rolls=rolls,
		selected_index=selected,
		individual_results=chosen.individual_results,
		dice_total=chosen.result_total,
		modifier_terms=terms,
		modifier_total=modifier_total,
		natural=_natural_value(expression, chosen),
		total=total,
		preview=preview if include_steps else None,
		steps=tuple(preview.steps) if include_steps else (),
	)


__all__ = [
	"ADVANTAGE_DOWN",
	"ADVANTAGE_MODES",
	"ADVANTAGE_NORMAL",
	"ADVANTAGE_UP",
	"DEFAULT_CHECK_DICE",
	"FixedRolls",
	"MAX_CHECK_DICE_COUNT",
	"MAX_CHECK_MODIFIERS",
	"CheckOutcome",
	"CheckRequest",
	"CheckResolutionError",
	"resolve_check",
]
