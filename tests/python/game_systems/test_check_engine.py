# tests/python/game_systems/test_check_engine.py

"""Единая вычислительная основа проверок (ТЗ §10).

Проверяет ядро ``check_engine`` без БД и без HTTP:
- один и тот же профиль, состояние и грани дают один итог;
- модификатор берётся расчётом формул профиля, а не из ввода;
- преимущество и помеха выбирают один из двух бросков;
- проба с явными гранями воспроизводима и требует точного числа граней;
- недопустимая ссылка, выражение или режим отклоняются.
"""

from __future__ import annotations
import unittest

from fastapi import Response

from backend.app.modules.game_systems.rules.check_engine import (ADVANTAGE_DOWN, ADVANTAGE_NORMAL, ADVANTAGE_UP, CheckRequest,
	CheckResolutionError, FixedRolls, resolve_check)
from backend.app.modules.game_systems.rules.dice_engine import DiceExpression
from backend.app.modules.game_systems.schemas.game_rules import RulesProfile, SheetState


def profile_data(*, wisdom: int = 12, prof: int = 2, bonus: int = 0) -> dict:
	"""Профиль с одной производной проверкой: восприятие как (wisen-10)//2 + prof."""
	return {
		"schema_version": 4,
		"calculations": {
			"attributes": {
				"wisdom": {"label": "Мудрость", "field_type": "integer", "min_value": 3, "max_value": 30},
				"proficiency": {"label": "Бонус мастерства", "field_type": "integer", "min_value": 0, "max_value": 12},
				"bonus": {"label": "Постоянная прибавка", "field_type": "integer", "min_value": -20, "max_value": 20},
			},
			"derived": {
				"perception": {
					"label": "Восприятие",
					"formula": {
						"operation": "sum",
						"arguments": [
							{
								"operation": "floor_div",
								"arguments": [
									{"operation": "subtract", "arguments": ["attribute.wisdom", 10]},
									2,
								],
							},
							"attribute.proficiency",
							"attribute.bonus",
						],
					},
				},
			},
		},
		"initial_attributes": {"wisdom": wisdom, "proficiency": prof, "bonus": bonus},
		"resources": {},
	}


def state_data(**overrides) -> dict:
	attributes = {"wisdom": 12, "proficiency": 2, "bonus": 0}
	attributes.update(overrides)

	return {"schema_version": 1, "attributes": attributes}


class CheckEngineTests(unittest.TestCase):
    """Чистое вычисление проверки."""

    def test_modifier_comes_from_profile_formula(self):
        """Мудрость 12 → +1, мастерство 2 → восприятие +3; грань 15 даёт 18."""
        outcome = resolve_check(
            RulesProfile.model_validate(profile_data(wisdom=12, prof=2)),
            SheetState.model_validate(state_data()),
            CheckRequest.build(modifiers=["stat.perception"]),
            randbelow=FixedRolls([15]),
        )

        self.assertEqual(outcome.dice_total, 15)
        self.assertEqual(outcome.modifier_terms, (("stat.perception", 3),))
        self.assertEqual(outcome.modifier_total, 3)
        self.assertEqual(outcome.total, 18)
        self.assertEqual(outcome.natural, 15)
        self.assertEqual(outcome.formula, "1d20")
        self.assertEqual(outcome.resolved_formula, "1d20+3")

    def test_negative_modifier_is_rendered_with_sign(self):
        outcome = resolve_check(
            RulesProfile.model_validate(profile_data(wisdom=8, prof=0)),
            SheetState.model_validate(state_data(wisdom=8, proficiency=0)),
            CheckRequest.build(modifiers=["stat.perception"]),
            randbelow=FixedRolls([4]),
        )

        self.assertEqual(outcome.modifier_total, -1)
        self.assertEqual(outcome.total, 3)
        self.assertEqual(outcome.resolved_formula, "1d20-1")

    def test_zero_modifier_keeps_bare_expression(self):
        outcome = resolve_check(
            RulesProfile.model_validate(profile_data()),
            SheetState.model_validate(state_data()),
            CheckRequest.build(),
            randbelow=FixedRolls([9]),
        )

        self.assertEqual(outcome.modifier_total, 0)
        self.assertEqual(outcome.formula, "1d20")
        self.assertEqual(outcome.resolved_formula, "1d20")
        self.assertEqual(outcome.total, 9)

    def test_attribute_reference_is_allowed_alongside_derived(self):
        outcome = resolve_check(
            RulesProfile.model_validate(profile_data(wisdom=16, prof=3)),
            SheetState.model_validate(state_data(wisdom=16, proficiency=3)),
            CheckRequest.build(modifiers=["attribute.wisdom", "stat.perception"]),
            randbelow=FixedRolls([10]),
        )

        self.assertEqual(outcome.modifier_terms, (("attribute.wisdom", 16), ("stat.perception", 6)))
        self.assertEqual(outcome.total, 32)

    def test_same_inputs_produce_same_outcome(self):
        """Проба автора и бросок игрока на том же профиле не расходятся."""
        profile = RulesProfile.model_validate(profile_data(wisdom=14, prof=2))
        state = SheetState.model_validate(state_data(wisdom=14, proficiency=2))
        request = CheckRequest.build(modifiers=["stat.perception"])

        first = resolve_check(profile, state, request, randbelow=FixedRolls([7]))
        second = resolve_check(profile, state, request, randbelow=FixedRolls([7]))

        self.assertEqual(first.total, second.total)
        self.assertEqual(first.individual_results, second.individual_results)
        self.assertEqual(first.modifier_total, second.modifier_total)

    def test_preview_and_steps_are_optional(self):
        outcome = resolve_check(
            RulesProfile.model_validate(profile_data()),
            SheetState.model_validate(state_data()),
            CheckRequest.build(),
            randbelow=FixedRolls([11]),
        )

        self.assertIsNone(outcome.preview)
        self.assertEqual(outcome.steps, ())

        detailed = resolve_check(
            RulesProfile.model_validate(profile_data()),
            SheetState.model_validate(state_data()),
            CheckRequest.build(),
            randbelow=FixedRolls([11]),
            include_steps=True,
        )

        self.assertIsNotNone(detailed.preview)
        self.assertTrue(detailed.steps)

    def test_real_dice_are_used_without_generator(self):
        outcome = resolve_check(
            RulesProfile.model_validate(profile_data()),
            SheetState.model_validate(state_data()),
            CheckRequest.build(),
        )

        self.assertEqual(len(outcome.individual_results), 1)
        self.assertTrue(1 <= outcome.natural <= 20)
        self.assertEqual(outcome.total, outcome.natural + outcome.modifier_total)


class AdvantageTests(unittest.TestCase):
    """Преимущество и помеха: бросаются две кости, берётся одна."""

    def test_advantage_keeps_higher(self):
        outcome = resolve_check(
            RulesProfile.model_validate(profile_data()),
            SheetState.model_validate(state_data()),
            CheckRequest.build(modifiers=["stat.perception"], advantage=ADVANTAGE_UP),
            randbelow=FixedRolls([5, 17]),
        )

        self.assertEqual(len(outcome.rolls), 2)
        self.assertEqual(outcome.selected_index, 1)
        self.assertEqual(outcome.natural, 17)
        self.assertEqual(outcome.total, 20)
        self.assertEqual(outcome.individual_results, (17,))

    def test_disadvantage_keeps_lower(self):
        outcome = resolve_check(
            RulesProfile.model_validate(profile_data()),
            SheetState.model_validate(state_data()),
            CheckRequest.build(advantage=ADVANTAGE_DOWN),
            randbelow=FixedRolls([5, 17]),
        )

        self.assertEqual(outcome.selected_index, 0)
        self.assertEqual(outcome.natural, 5)

    def test_tie_keeps_first_roll(self):
        outcome = resolve_check(
            RulesProfile.model_validate(profile_data()),
            SheetState.model_validate(state_data()),
            CheckRequest.build(advantage=ADVANTAGE_UP),
            randbelow=FixedRolls([12, 12]),
        )

        self.assertEqual(outcome.selected_index, 0)

    def test_constant_part_survives_single_die_check(self):
        """1d20+2 как выражение остаётся броском одной кости — режим доступен."""
        outcome = resolve_check(
            RulesProfile.model_validate(profile_data()),
            SheetState.model_validate(state_data()),
            CheckRequest.build(dice="1d20+2", advantage=ADVANTAGE_DOWN),
            randbelow=FixedRolls([6, 19]),
        )

        self.assertEqual(outcome.dice_total, 8, "8 = 6 + 2 — выброс меньшего броска")
        self.assertEqual(outcome.natural, 6, "критический исход считается по кости, а не по сумме")

    def test_advantage_rejected_for_several_dice(self):
        with self.assertRaises(CheckResolutionError):
            resolve_check(
                RulesProfile.model_validate(profile_data()),
                SheetState.model_validate(state_data()),
                CheckRequest.build(dice="2d6", advantage=ADVANTAGE_UP),
                randbelow=FixedRolls([1, 2, 3, 4]),
            )

    def test_normal_mode_rolls_once(self):
        outcome = resolve_check(
            RulesProfile.model_validate(profile_data()),
            SheetState.model_validate(state_data()),
            CheckRequest.build(dice="2d6"),
            randbelow=FixedRolls([3, 4]),
        )

        self.assertEqual(outcome.advantage, ADVANTAGE_NORMAL)
        self.assertEqual(len(outcome.rolls), 1)
        self.assertEqual(outcome.dice_total, 7)
        self.assertIsNone(outcome.natural)


class CheckRequestTests(unittest.TestCase):
    """Границы запроса проверки."""

    def test_defaults(self):
        request = CheckRequest.build()

        self.assertEqual(request.dice, "1d20")
        self.assertEqual(request.modifiers, ())
        self.assertEqual(request.advantage, ADVANTAGE_NORMAL)

    def test_unknown_reference_is_rejected(self):
        """Формат ссылки верный, но показателя в профиле нет — отказ на резолве."""
        with self.assertRaises(CheckResolutionError):
            resolve_check(
                RulesProfile.model_validate(profile_data()),
                SheetState.model_validate(state_data()),
                CheckRequest.build(modifiers=["stat.nothere"]),
                randbelow=FixedRolls([5]),
            )

    def test_plain_number_modifier_is_rejected(self):
        """Модификатор числом запрещён: его считает профиль."""
        with self.assertRaises(CheckResolutionError):
            CheckRequest.build(modifiers=["3"])

    def test_duplicate_references_are_rejected(self):
        with self.assertRaises(CheckResolutionError):
            CheckRequest.build(modifiers=["stat.perception", "stat.perception"])

    def test_bad_advantage_is_rejected(self):
        with self.assertRaises(CheckResolutionError):
            CheckRequest.build(advantage="super")

    def test_bad_dice_is_rejected(self):
        with self.assertRaises(CheckResolutionError):
            CheckRequest.build(dice="d20")

    def test_missing_profile_reference_reports_code(self):
        """Ссылка на существующий, но не вычисляемый показатель ловится на резолве."""
        with self.assertRaises(CheckResolutionError) as caught:
            resolve_check(
                RulesProfile.model_validate(profile_data()),
                SheetState.model_validate(state_data()),
                CheckRequest.build(modifiers=["attribute.absent"]),
                randbelow=FixedRolls([5]),
            )

        self.assertIn("absent", str(caught.exception))


class FixedRollsTests(unittest.TestCase):
    """Явные грани пробы: точно и без лишних значений."""

    def test_values_are_one_based(self):
        rolls = FixedRolls([20])

        self.assertEqual(rolls(20), 19)
        rolls.assert_exhausted()

    def test_value_over_sides_is_rejected(self):
        with self.assertRaises(CheckResolutionError):
            FixedRolls([21])(20)

    def test_missing_value_is_rejected(self):
        rolls = FixedRolls([3])
        rolls(6)

        with self.assertRaises(CheckResolutionError):
            rolls(6)

    def test_extra_value_is_reported(self):
        rolls = FixedRolls([3, 4])
        rolls(6)

        with self.assertRaises(CheckResolutionError):
            rolls.assert_exhausted()


class DiceEngineRelocationTests(unittest.TestCase):
    """Язык бросков живёт в вычислительном ядре, а не в игровом модуле."""

    def test_expression_still_parses(self):
        expression = DiceExpression.parse("2d6+3")

        self.assertEqual(len(expression.terms), 2)
        self.assertEqual(expression.roll(FixedRolls([4, 5])).result_total, 12)

    def test_game_module_has_no_own_copy(self):
        from importlib.util import find_spec

        self.assertIsNone(find_spec("backend.app.modules.games.services.dice_engine"))


class CheckPreviewEndpointTests(unittest.TestCase):
    """HTTP-слой пробы отдаёт ровно то, что посчитало ядро."""

    def _preview(self, **fields):
        from backend.app.modules.game_systems.routers.calculations import preview_check_rules
        from backend.app.modules.game_systems.schemas.rules.rule_checks import CheckPreviewInput

        payload = {"rules": profile_data(wisdom=14, prof=2), "state": state_data(wisdom=14, proficiency=2)}
        payload.update(fields)

        return preview_check_rules(CheckPreviewInput.model_validate(payload), Response())

    def test_explicit_dice_are_reproducible(self):
        first = self._preview(dice="1d20", modifiers=["stat.perception"], dice_values=[15])
        second = self._preview(dice="1d20", modifiers=["stat.perception"], dice_values=[15])

        self.assertEqual(first.model_dump(), second.model_dump())
        self.assertEqual(first.total, 19)
        self.assertEqual(first.natural, 15)
        self.assertEqual([term.value for term in first.modifier_terms], [4])
        self.assertTrue(first.steps, "проба возвращает разбор вычисления модификатора")
        self.assertIsNotNone(first.preview)

    def test_advantage_returns_both_rolls(self):
        result = self._preview(dice="1d20", dice_values=[5, 17], advantage="advantage")

        self.assertEqual(len(result.rolls), 2)
        self.assertEqual(result.selected_index, 1)
        self.assertEqual(result.total, 17)

    def test_extra_dice_value_is_rejected(self):
        from fastapi import HTTPException

        with self.assertRaises(HTTPException) as caught:
            self._preview(dice="1d20", dice_values=[5, 6])

        self.assertEqual(caught.exception.status_code, 422)

    def test_missing_dice_value_is_rejected(self):
        from fastapi import HTTPException

        with self.assertRaises(HTTPException) as caught:
            self._preview(dice="2d6", dice_values=[3])

        self.assertEqual(caught.exception.status_code, 422)

    def test_unknown_modifier_reference_is_rejected(self):
        from fastapi import HTTPException

        with self.assertRaises(HTTPException) as caught:
            self._preview(dice="1d20", modifiers=["stat.absent"], dice_values=[10])

        self.assertEqual(caught.exception.status_code, 422)

    def test_preview_without_dice_values_rolls_for_real(self):
        result = self._preview(dice="1d20", modifiers=["stat.perception"])

        self.assertTrue(1 <= result.natural <= 20)
        self.assertEqual(result.total, result.natural + 4)


if __name__ == "__main__":
    unittest.main()
