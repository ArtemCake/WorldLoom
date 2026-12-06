# tests/python/game_systems/test_publication_diagnostics.py

"""ПР-05: отказ публикации содержит диагностическую строку с кодами.

Требование ТЗ: «Проблемам указывается разрешённый путь до определения или
зависимости. Крупная диагностика имеет сводный итог и выдаётся частями; обход
графа завершается и при циклах».

Сценарии:
- Цикл в derived → «цикл зависимостей» в тексте ошибки.
- Неизвестная ссылка ресурса → код ресурса и ссылки в тексте.
- Недопустимый максимум ресурса → код ресурса в тексте.
- Публикация с циклом в черновике → GameSystemRulesConflict, БД не тронута,
  черновик остаётся доступным.
- validation_reason: склейка строк, обрезка, пустой текст.
"""

import pytest
from uuid import uuid4

from backend.app.modules.game_systems.errors import (
	GameSystemRulesConflict,
	InvalidGameSystemRules,
	validation_reason,
)


# ═══════════════════════════════════════════════
# validation_reason
# ═══════════════════════════════════════════════

class TestValidationReason:
	"""Функция сбора причины ошибки в одну строку."""

	def test_single_line_returns_unwrapped(self):
		exc = ValueError("цикл зависимостей")
		assert validation_reason(exc) == "цикл зависимостей"

	def test_multiline_joined(self):
		exc = ValueError("неизвестный ресурс: foo\nнеизвестный ресурс: bar")
		reason = validation_reason(exc)
		assert "foo" in reason
		assert "bar" in reason

	def test_empty_text_default(self):
		exc = ValueError()
		assert validation_reason(exc) == "причина не указана"

	def test_long_text_truncated(self):
		exc = ValueError("x" * 1000)
		result = validation_reason(exc)
		assert len(result) <= 300
		assert result.endswith("…")

	def test_short_text_not_truncated(self):
		assert validation_reason(ValueError("короткая")) == "короткая"


# ═══════════════════════════════════════════════
# Профили-фикстуры
# ═══════════════════════════════════════════════

def cycle_profile() -> dict:
	"""Профиль с циклом: a → b → a."""
	return {
		"schema_version": 4,
		"calculations": {
			"attributes": {
				"base": {"label": "База", "field_type": "integer", "min_value": 0, "max_value": 20},
			},
			"derived": {
				"a": {
					"label": "A",
					"formula": {"operation": "sum", "arguments": [1, "stat.b"]},
				},
				"b": {
					"label": "B",
					"formula": {"operation": "sum", "arguments": [1, "stat.a"]},
				},
			},
		},
		"initial_attributes": {"base": 0},
		"resources": {},
	}


def unknown_resource_reference_profile() -> dict:
	"""Максимум ресурса ссылается на несуществующий показатель."""
	return {
		"schema_version": 4,
		"calculations": {
			"attributes": {
				"base": {"label": "База", "field_type": "integer", "min_value": 0, "max_value": 20},
			},
			"derived": {},
		},
		"initial_attributes": {"base": 0},
		"resources": {
			"mana": {
				"label": "Мана",
				"maximum": "attribute.missing",
				"initial": "full",
			},
		},
	}


def out_of_range_resource_profile() -> dict:
	"""Максимум ресурса отрицательный — вне допустимого диапазона."""
	return {
		"schema_version": 4,
		"calculations": {
			"attributes": {
				"base": {"label": "База", "field_type": "integer", "min_value": 0, "max_value": 20},
			},
			"derived": {},
		},
		"initial_attributes": {"base": 0},
		"resources": {
			"mana": {"label": "Мана", "maximum": -5, "initial": "full"},
		},
	}


def unknown_attribute_profile() -> dict:
	"""Формула ссылается на несуществующий attribute."""
	return {
		"schema_version": 4,
		"calculations": {
			"attributes": {
				"str": {"label": "STR", "field_type": "integer", "min_value": 0, "max_value": 20},
			},
			"derived": {
				"total": {
					"label": "Итог",
					"formula": {"operation": "sum", "arguments": [1, "attribute.missing"]},
				},
			},
		},
		"initial_attributes": {"str": 0},
		"resources": {},
	}


def mechanic_content(profile: dict) -> dict:
	"""Привести профиль schema_version=4 к механике schema_version=1."""
	return {
		"schema_version": 1,
		"calculations": profile["calculations"],
		"initial_attributes": profile["initial_attributes"],
		"resources": profile["resources"],
	}


def valid_profile() -> dict:
	"""Валидный профиль без циклов — основа для тестов overrides."""
	return {
		"schema_version": 4,
		"calculations": {
			"attributes": {
				"base": {"label": "База", "field_type": "integer", "min_value": 0, "max_value": 20},
			},
			"derived": {
				"total": {
					"label": "Итог",
					"formula": {"operation": "sum", "arguments": ["attribute.base", 5]},
				},
			},
		},
		"initial_attributes": {"base": 0},
		"resources": {},
	}


# ═══════════════════════════════════════════════
# mechanic_service: сохранение черновика механики
# ═══════════════════════════════════════════════

class TestMechanicPayload:
	"""ПР-05: черновик механики с неисполнимой основой отклоняется с диагностикой."""

	def test_cycle_raises_with_cycle_keyword(self):
		from backend.app.modules.game_systems.services import mechanic_service

		with pytest.raises(InvalidGameSystemRules) as exc_info:
			mechanic_service._mechanic_payload(mechanic_content(cycle_profile()))

		reason = str(exc_info.value).lower()
		assert "цикл" in reason

	def test_cycle_names_unresolved_codes(self):
		from backend.app.modules.game_systems.services import mechanic_service

		with pytest.raises(InvalidGameSystemRules) as exc_info:
			mechanic_service._mechanic_payload(mechanic_content(cycle_profile()))

		reason = str(exc_info.value)
		assert "a" in reason and "b" in reason

	def test_unknown_resource_reference_names_resource_and_target(self):
		from backend.app.modules.game_systems.services import mechanic_service

		with pytest.raises(InvalidGameSystemRules) as exc_info:
			mechanic_service._mechanic_payload(
				mechanic_content(unknown_resource_reference_profile())
			)

		reason = str(exc_info.value)
		assert "mana" in reason
		assert "attribute.missing" in reason

	def test_out_of_range_maximum_names_resource(self):
		from backend.app.modules.game_systems.services import mechanic_service

		with pytest.raises(InvalidGameSystemRules) as exc_info:
			mechanic_service._mechanic_payload(
				mechanic_content(out_of_range_resource_profile())
			)

		assert "mana" in str(exc_info.value)

	def test_unknown_attribute_names_target(self):
		from backend.app.modules.game_systems.services import mechanic_service

		with pytest.raises(InvalidGameSystemRules) as exc_info:
			mechanic_service._mechanic_payload(
				mechanic_content(unknown_attribute_profile())
			)

		assert "missing" in str(exc_info.value)


# ═══════════════════════════════════════════════
# editor_service: публикация отклоняется с диагностикой
# ═══════════════════════════════════════════════

class TestPublishRulesPayload:
	"""ПР-05: сохранённый черновик с циклом не проходит проверку публикации."""

	def test_cycle_raises_value_error(self):
		from backend.app.modules.game_systems.services import editor_service

		with pytest.raises(ValueError) as exc_info:
			editor_service._rules_payload(cycle_profile())

		assert "цикл" in str(exc_info.value).lower()

	def test_unknown_resource_reference_names_code(self):
		from backend.app.modules.game_systems.services import editor_service

		with pytest.raises(ValueError) as exc_info:
			editor_service._rules_payload(unknown_resource_reference_profile())

		reason = str(exc_info.value)
		assert "mana" in reason
		assert "attribute.missing" in reason


class TestPublishBlocked:
	"""ПР-05: публикация с циклом блокируется, черновик остаётся доступным."""

	def test_publish_cycle_does_not_touch_database(self, monkeypatch):
		import asyncio
		from datetime import datetime, timezone
		from types import SimpleNamespace
		from unittest.mock import AsyncMock

		from backend.app.modules.game_systems.schemas.game_rules import GameSystemRulesPublish
		from backend.app.modules.game_systems.services import editor_service

		session = SimpleNamespace(new=(), dirty=(), deleted=(), execute=AsyncMock())
		system = {"is_active": True, "rules_engine_version": "1.0"}

		now = datetime.now(timezone.utc)
		mechanic = {
			"id": uuid4(),
			"system_id": uuid4(),
			"revision": 5,
			"engine_version_id": None,
			"mechanic_overrides_json": None,
			"mechanic_json": mechanic_content(cycle_profile()),
			"created_at": now,
			"updated_at": now,
		}
		text = {
			"id": uuid4(),
			"revision": 5,
			"text_json": {"schema_version": 1, "chapters": {}},
		}

		monkeypatch.setattr(editor_service, "_get_system", AsyncMock(return_value=system))
		monkeypatch.setattr(
			editor_service,
			"_find_draft_rows",
			AsyncMock(return_value=(mechanic, text)),
		)

		data = GameSystemRulesPublish(expected_revision=5)

		with pytest.raises(GameSystemRulesConflict) as exc_info:
			asyncio.run(editor_service.publish_rules_version(session, uuid4(), data))

		session.execute.assert_not_awaited()
		assert mechanic["revision"] == 5
		assert "цикл" in str(exc_info.value).lower()


# ═══════════════════════════════════════════════
# system_rule_origin: основа с циклом
# ═══════════════════════════════════════════════

class TestOriginAssembly:
	"""ПР-05: публикуемая основа и переопределения с циклом отклоняются."""

	def test_published_base_with_cycle_is_conflict(self):
		from backend.app.modules.game_systems.services import system_rule_origin

		version = {
			"id": uuid4(),
			"rules_engine_version": "1.0",
			"rules_json": cycle_profile(),
		}

		with pytest.raises(GameSystemRulesConflict) as exc_info:
			system_rule_origin._assemble(version, {}, "1.0", stored=True)

		assert "цикл" in str(exc_info.value).lower()

	def test_broken_base_is_conflict_even_for_draft(self):
		"""Сломанная опубликованная основа — конфликт данных, а не ввода.

		Проверка основы стоит до ветвления stored/draft: автор не должен
		получить InvalidGameSystemRules про свои переопределения, когда
		испорчена сама опубликованная версия.
		"""
		from backend.app.modules.game_systems.services import system_rule_origin

		version = {
			"id": uuid4(),
			"rules_engine_version": "1.0",
			"rules_json": cycle_profile(),
		}

		with pytest.raises(GameSystemRulesConflict) as exc_info:
			system_rule_origin._assemble(version, {}, "1.0", stored=False)

		assert "цикл" in str(exc_info.value).lower()

	def test_overrides_introducing_cycle_are_reported(self):
		"""Цикл, появившийся из-за переопределения, тоже диагностируется."""
		from backend.app.modules.game_systems.services import system_rule_origin

		version = {
			"id": uuid4(),
			"rules_engine_version": "1.0",
			"rules_json": valid_profile(),
		}
		overrides = {"calculations": cycle_profile()["calculations"]}

		with pytest.raises(InvalidGameSystemRules) as exc_info:
			system_rule_origin._assemble(version, overrides, "1.0", stored=False)

		assert "цикл" in str(exc_info.value).lower()
