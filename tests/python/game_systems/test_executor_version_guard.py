# tests/python/game_systems/test_executor_version_guard.py

"""ПР-51 (§15.1): новый выпуск не выпускается на устаревшей проверке.

Требование: после изменения зависимости или обновления исполнителя
сборка профиля обязана отказаться, а не выдать результат, рассчитанный
старым исполнителем. Старый комплект при этом либо сохраняет семантику,
либо даёт явную диагностику.

Проверяется путь сборки ``system_rule_origin._assemble`` и путь выпуска
``editor_service.publish_rules_version`` для черновика, привязанного к
опубликованной основе:

- несовпадение ``rules_engine_version`` основы и системы блокирует сборку
  с явной диагностикой;
- диагностика о версии не маскируется более поздней проверкой
  переопределений (сверка версии выполняется первой);
- выпуск не доходит до записи версий и не потребляет ревизию черновика;
- самостоятельный черновик (без основы) проверке версии не подлежит.
"""

from __future__ import annotations

import asyncio
from datetime import datetime, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock
from uuid import uuid4

import pytest

from backend.app.modules.game_systems.errors import GameSystemRulesConflict
from backend.app.modules.game_systems.rules.mechanic_codec import profile_to_mechanic
from backend.app.modules.game_systems.schemas.game_rules import GameSystemRulesPublish
from backend.app.modules.game_systems.services import editor_service, system_rule_origin

SYSTEM_EXECUTOR = "2.0"
BASE_EXECUTOR = "1.0"


def profile_data(divisor: int = 2) -> dict:
	return {
		"schema_version": 4,
		"calculations": {
			"attributes": {
				"divisor": {
					"label": "Делитель",
					"field_type": "integer",
					"min_value": 0,
					"max_value": 10,
				},
			},
			"derived": {
				"result": {
					"label": "Результат",
					"short_label": "Рез",
					"formula": {
						"operation": "floor_div",
						"arguments": [10, "attribute.divisor"],
					},
				},
			},
		},
		"initial_attributes": {"divisor": divisor},
		"resources": {},
	}


def base_version(*, executor: str = BASE_EXECUTOR, overrides: dict | None = None) -> dict:
	"""Опубликованная основа-исполнитель с собственной версией правил."""
	return {
		"id": uuid4(),
		"engine_id": uuid4(),
		"rules_engine_version": executor,
		"rules_json": profile_data(2),
		"owner_id": None,
		"visibility": "public",
		"is_active": True,
	}


def _mapping_result(row):
	"""Мок запроса, у которого ``mappings().one_or_none()`` отдаёт строку."""

	class _Mappings:
		def one_or_none(self):
			return row

	class _Result:
		def mappings(self):
			return _Mappings()

	return _Result()


# ---------- §15.1: сборка профиля ----------

def test_assembly_refuses_outdated_executor():
	"""Версия исполнителя основы ниже версии системы — сборка заблокирована."""
	version = base_version(executor=BASE_EXECUTOR)

	with pytest.raises(GameSystemRulesConflict, match="Версии программного исполнителя"):
		system_rule_origin._assemble(version, {"initial_attributes": {"divisor": 4}}, SYSTEM_EXECUTOR, stored=True)


def test_assembly_refuses_outdated_executor_for_draft_mode():
	"""Черновой режим не ослабляет проверку версии исполнителя."""
	version = base_version(executor=BASE_EXECUTOR)

	with pytest.raises(GameSystemRulesConflict, match="Версии программного исполнителя"):
		system_rule_origin._assemble(
			version,
			{"initial_attributes": {"divisor": 4}},
			SYSTEM_EXECUTOR,
			stored=False,
			draft_mode=True,
		)


def test_version_diagnosis_is_not_masked_by_override_check():
	"""Несовместимые переопределения не подменяют диагностику о версии.

	Сверка версии исполнителя выполняется до разбора переопределений:
	иначе автор черновика получил бы сообщение о формулах там, где
	на самом деле устарел исполнитель.
	"""
	version = base_version(executor=BASE_EXECUTOR)
	broken_overrides = {"initial_attributes": {"divisor": 0}}

	with pytest.raises(GameSystemRulesConflict, match="Версии программного исполнителя") as mismatch:
		system_rule_origin._assemble(version, broken_overrides, SYSTEM_EXECUTOR, stored=True)

	with pytest.raises(GameSystemRulesConflict, match="не позволяют собрать профиль") as override_error:
		system_rule_origin._assemble(version, broken_overrides, BASE_EXECUTOR, stored=True)

	assert "Версии программного исполнителя" not in str(override_error.value)
	assert "не позволяют собрать профиль" not in str(mismatch.value)


def test_matching_executor_still_assembles():
	"""Совпадение версий оставляет прежнее поведение — сборку без отказа."""
	version = base_version(executor=BASE_EXECUTOR)

	result = system_rule_origin._assemble(version, {"initial_attributes": {"divisor": 4}}, BASE_EXECUTOR, stored=True)

	assert result["engine_version_id"] == version["id"]
	assert result["rules_json"]["initial_attributes"]["divisor"] == 4


# ---------- §15.1: выпуск ----------

def _linked_draft(*, revision: int = 3, executor: str = BASE_EXECUTOR) -> tuple[dict, dict]:
	"""Пара черновиков, привязанных к опубликованной основе."""
	now = datetime.now(timezone.utc)
	mechanic = {
		"id": uuid4(),
		"system_id": uuid4(),
		"revision": revision,
		"engine_version_id": uuid4(),
		"mechanic_overrides_json": {"initial_attributes": {"divisor": 4}},
		"mechanic_json": profile_to_mechanic(profile_data(4)),
		"created_at": now,
		"updated_at": now,
	}
	text = {"id": uuid4(), "revision": revision, "text_json": {"schema_version": 1, "chapters": {}}}
	return mechanic, text


def _publish_session(version_row: dict) -> SimpleNamespace:
	"""Сессия, отвечающая только на загрузку сохранённой основы."""
	return SimpleNamespace(
		new=(),
		dirty=(),
		deleted=(),
		execute=AsyncMock(return_value=_mapping_result(version_row)),
	)


def test_publication_refused_when_executor_versions_differ(monkeypatch):
	"""Выпуск черновика на устаревшей основе блокируется до записи версий."""
	mechanic, text = _linked_draft()
	system = {"is_active": True, "rules_engine_version": SYSTEM_EXECUTOR}
	session = _publish_session(base_version(executor=BASE_EXECUTOR))

	monkeypatch.setattr(editor_service, "_get_system", AsyncMock(return_value=system))
	monkeypatch.setattr(editor_service, "_find_draft_rows", AsyncMock(return_value=(mechanic, text)))

	with pytest.raises(GameSystemRulesConflict, match="Версии программного исполнителя"):
		asyncio.run(editor_service.publish_rules_version(session, uuid4(), GameSystemRulesPublish(expected_revision=3)))

	# Запрошена только сохранённая основа: вставки версий механики, текста и
	# комплекта не выполнялись, текущая версия системы не закреплялась.
	assert session.execute.await_count == 1
	# Ревизия черновика не потреблена — черновик доступен для исправления.
	assert mechanic["revision"] == 3


def test_publication_checks_origin_before_writing_versions(monkeypatch):
	"""Проверка происхождения предшествует вычислению номера версии.

	Если бы номер версии выбирался раньше, отказ оставил бы в черновике
	след попытки выпуска и создал бы разрыв нумерации.
	"""
	mechanic, text = _linked_draft()
	system = {"is_active": True, "rules_engine_version": SYSTEM_EXECUTOR}
	calls: list[str] = []

	async def execute(statement, *args, **kwargs):
		calls.append(str(statement).splitlines()[0])
		return _mapping_result(base_version(executor=BASE_EXECUTOR))

	session = SimpleNamespace(new=(), dirty=(), deleted=(), execute=AsyncMock(side_effect=execute))

	monkeypatch.setattr(editor_service, "_get_system", AsyncMock(return_value=system))
	monkeypatch.setattr(editor_service, "_find_draft_rows", AsyncMock(return_value=(mechanic, text)))

	with pytest.raises(GameSystemRulesConflict):
		asyncio.run(editor_service.publish_rules_version(session, uuid4(), GameSystemRulesPublish(expected_revision=3)))

	# Запрошена таблица версий исполнителя (основ), а не нумерация версий системы.
	assert len(calls) == 1
	assert "rule_engine_versions" in calls[0]


def test_standalone_draft_skips_executor_check(monkeypatch):
	"""Черновик без основы не связан с исполнителем — сверка не требуется.

	Иначе обновление исполнителя заблокировало бы публикацию систем,
	которые к нему никогда не обращались.
	"""
	session = _publish_session(base_version(executor=BASE_EXECUTOR))
	draft = {"engine_version_id": None, "rules_overrides_json": None}

	origin = asyncio.run(system_rule_origin.origin_for_publication(session, draft, SYSTEM_EXECUTOR, profile_data(4)))

	assert origin == {}
	session.execute.assert_not_awaited()


if __name__ == "__main__":
	pytest.main([__file__])
