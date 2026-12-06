# tests/python/characters/test_command_idempotency.py

"""ПР-14, ПР-45, ПР-52 (§15.2): повтор команды не создаёт второго результата.

Клиент, у которого потерян ответ на запись, повторяет команду с тем же
ключом ``request_id``. Повтор обязан вернуть исход исходной операции, а
не списать второй раз. Намеренный новый бросок — отдельная операция с
другим ключом.

Проверяется на списаниях, восстановлениях и ручной правке запасов:
у каждой записи журнала причин хранится ключ команды, а частичный
уникальный индекс ``(owner_key, request_id, code)`` не даёт второй
записи той же команды даже при обходе сервиса.
"""

from __future__ import annotations

import asyncio
import os
import unittest
from uuid import uuid4

from sqlalchemy import select, text
from sqlalchemy.engine import make_url
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.pool import NullPool

from backend.app.infrastructure.database.model_registry import configure_models

configure_models()

from backend.app.modules.characters.models import Character, SheetResourceChange, SheetResourceValue
from backend.app.modules.characters.services import resource_service as resources
from backend.app.modules.game_systems.models.system_versions import GameSystemMechanicVersion
from backend.app.modules.game_systems.rules.mechanic_codec import profile_to_mechanic
from backend.app.modules.game_systems.schemas.game_rules import RulesProfile
from tests.python.rules.pg_support import (
	USER_INSERT_SQL,
	PostgresTestCase,
	apply_migrations,
	require_connection,
	system_values,
	user_values,
)

_VERSIONS = GameSystemMechanicVersion.__table__
_CHARACTERS = Character.__table__

# Профиль как в test_resource_service: фиксированный максимум и максимум
# через ссылку на показатель; восстановление short_rest даёт +5 к mana.
_PROFILE = {
	"schema_version": 4,
	"calculations": {
		"attributes": {
			"constitution": {"label": "Телосложение", "min_value": 0, "max_value": 20},
		},
		"derived": {},
	},
	"initial_attributes": {"constitution": 10},
	"resources": {
		"mana": {
			"label": "Мана",
			"maximum": 10,
			"initial": "full",
			"recovery": {"short_rest": 5, "long_rest": "full"},
		},
		"focus": {
			"label": "Фокус",
			"maximum": "attribute.constitution",
			"initial": "full",
			"recovery": {"long_rest": "full"},
		},
	},
}

_STATE = {"schema_version": 1, "attributes": {"constitution": 10}}


def database_url():
	raw = os.environ.get("WORLDLOOM_RULES_TEST_URL")

	if not raw:
		raise unittest.SkipTest("Не задан WORLDLOOM_RULES_TEST_URL; проверка PostgreSQL не выполнялась")

	url = make_url(raw)

	if url.drivername != "postgresql+asyncpg":
		raise RuntimeError("Для тестов требуется подключение postgresql+asyncpg")

	if not url.database or not url.database.endswith(("_test", "_tests")):
		raise RuntimeError("Имя отдельной тестовой БД должно заканчиваться на _test или _tests")

	return url


class CommandIdempotencyPostgreSQLTests(PostgresTestCase):

	async def asyncSetUp(self):
		url = database_url()
		await require_connection(url)

		self.url = url
		self.schema = f"wl_p14_{uuid4().hex}"
		self.owner_id = uuid4()
		self.engine = None
		self.profile = RulesProfile.model_validate(_PROFILE)
		self.admin_engine = create_async_engine(url, poolclass=NullPool, hide_parameters=True)
		self.addAsyncCleanup(self.cleanup_database)

		async with self.admin_engine.begin() as connection:
			await connection.execute(text(f'CREATE SCHEMA "{self.schema}"'))

		self.engine = create_async_engine(
			url,
			poolclass=NullPool,
			hide_parameters=True,
			isolation_level="READ COMMITTED",
			connect_args={"server_settings": {"search_path": self.schema, "lock_timeout": "5000", "statement_timeout": "10000"}},
		)
		self.sessions = async_sessionmaker(self.engine, expire_on_commit=False)

		async with self.engine.begin() as connection:
			await connection.run_sync(apply_migrations)
			await connection.execute(USER_INSERT_SQL, user_values(self.owner_id))

	def new_connect_args(self):
		return {
			"server_settings": {
				"search_path": self.schema,
				"lock_timeout": "5000",
				"statement_timeout": "10000",
			}
		}

	async def cleanup_database(self):
		if self.engine is not None:
			await self.engine.dispose()

		try:
			async with self.admin_engine.begin() as connection:
				await connection.execute(text(f'DROP SCHEMA IF EXISTS "{self.schema}" CASCADE'))
		finally:
			await self.admin_engine.dispose()

	# ---------- инфраструктура ----------

	async def new_setup(self):
		"""Система, публикация правил и персонаж с начальными запасами."""
		values = system_values()

		async with self.sessions.begin() as session:
			await session.execute(
				text(
					"INSERT INTO game_systems (id, name, slug, rules_engine_version, is_active) "
					"VALUES (:id, :name, :slug, '1.0', true)"
				),
				{"id": values["id"], "name": values["name"], "slug": values["slug"]},
			)
			version_id = uuid4()
			await session.execute(
				_VERSIONS.insert().values(
					id=version_id,
					system_id=values["id"],
					version_number=1,
					source_draft_revision=1,
					mechanic_json=profile_to_mechanic(self.profile.model_dump(mode="json")),
					rules_engine_version="1.0",
				)
			)
			character_id = uuid4()
			await session.execute(
				_CHARACTERS.insert().values(
					id=character_id,
					user_id=self.owner_id,
					name=f"Персонаж {uuid4().hex[:8]}",
					revision=1,
					state_json=_STATE,
					state_rules_version_id=version_id,
				)
			)

		async with self.sessions.begin() as session:
			character = await session.get(Character, character_id)
			await resources.init_resources(session, character)

		return character_id

	async def raw_values(self, character_id):
		async with self.sessions() as session:
			rows = (
				await session.execute(
					select(SheetResourceValue.code, SheetResourceValue.value).where(
						SheetResourceValue.owner_key == character_id
					)
				)
			).all()

		return {code: value for code, value in rows}

	async def journal(self, character_id):
		"""Записи журнала причин с ключом команды."""
		async with self.sessions() as session:
			rows = (
				await session.execute(
					select(
						SheetResourceChange.code,
						SheetResourceChange.reason_type,
						SheetResourceChange.delta,
						SheetResourceChange.request_id,
					).where(SheetResourceChange.owner_key == character_id)
					.order_by(SheetResourceChange.created_at, SheetResourceChange.id)
				)
			).all()

		return [tuple(row) for row in rows]

	async def spend(self, character_id, amounts, *, request_id=None):
		async with self.sessions.begin() as session:
			character = await session.get(Character, character_id)
			state = await resources.spend_resources(session, character, amounts, request_id=request_id)

		return dict(state.values)

	async def restore(self, character_id, amounts, *, request_id=None):
		async with self.sessions.begin() as session:
			character = await session.get(Character, character_id)
			state = await resources.restore_resources(session, character, amounts, request_id=request_id)

		return dict(state.values)

	async def recover(self, character_id, event, *, request_id=None):
		async with self.sessions.begin() as session:
			character = await session.get(Character, character_id)
			state = await resources.recover_resources(session, character, event, request_id=request_id)

		return dict(state.values)

	async def set_value(self, character_id, code, value, *, request_id=None):
		async with self.sessions.begin() as session:
			character = await session.get(Character, character_id)
			state = await resources.set_resource_value(session, character, code, value, request_id=request_id)

		return dict(state.values)

	# ---------- §15.2: повтор той же команды ----------

	async def test_repeated_spend_with_same_request_id_is_single(self):
		"""Повтор списания с тем же ключом не списывает второй раз."""
		cid = await self.new_setup()  # mana = 10
		command = uuid4()

		after_first = await self.spend(cid, {"mana": 3}, request_id=command)
		self.assertEqual(after_first["mana"], 7)

		# Эмуляция потерянного ответа: клиент повторяет ту же команду.
		after_repeat = await self.spend(cid, {"mana": 3}, request_id=command)

		self.assertEqual(after_repeat["mana"], 7)
		self.assertEqual((await self.raw_values(cid))["mana"], 7)

		spend_rows = [row for row in await self.journal(cid) if row[1] == "spend"]
		self.assertEqual(spend_rows, [("mana", "spend", -3, command)])

	async def test_new_request_id_spends_again(self):
		"""Намеренный новый бросок — отдельная операция с другим ключом."""
		cid = await self.new_setup()

		await self.spend(cid, {"mana": 3}, request_id=uuid4())
		after_second = await self.spend(cid, {"mana": 3}, request_id=uuid4())

		self.assertEqual(after_second["mana"], 4)
		self.assertEqual((await self.raw_values(cid))["mana"], 4)

	async def test_spend_without_request_id_is_not_deduplicated(self):
		"""Команда без ключа выполняется как обычная: дедупликации нет."""
		cid = await self.new_setup()

		await self.spend(cid, {"mana": 3})
		after_second = await self.spend(cid, {"mana": 3})

		self.assertEqual(after_second["mana"], 4)

		spend_rows = [row for row in await self.journal(cid) if row[1] == "spend"]
		self.assertEqual([row[2] for row in spend_rows], [-3, -3])
		self.assertTrue(all(row[3] is None for row in spend_rows))

	async def test_repeat_covers_every_resource_of_command(self):
		"""Один ключ на команду из двух ресурсов: ни один не списан дважды."""
		cid = await self.new_setup()  # mana = 10, focus = 10
		command = uuid4()

		await self.spend(cid, {"mana": 2, "focus": 1}, request_id=command)
		after_repeat = await self.spend(cid, {"mana": 2, "focus": 1}, request_id=command)

		self.assertEqual((after_repeat["mana"], after_repeat["focus"]), (8, 9))
		self.assertEqual(await self.raw_values(cid), {"focus": 9, "mana": 8})

	async def test_repeated_restore_is_single(self):
		"""Повтор восстановления с тем же ключом не добавляет запас второй раз."""
		cid = await self.new_setup()
		command = uuid4()

		await self.spend(cid, {"mana": 6})  # mana = 4
		await self.restore(cid, {"mana": 3}, request_id=command)  # 7
		after_repeat = await self.restore(cid, {"mana": 3}, request_id=command)

		self.assertEqual(after_repeat["mana"], 7)
		self.assertEqual((await self.raw_values(cid))["mana"], 7)

	async def test_repeated_event_recovery_is_single(self):
		"""Повтор события восстановления с тем же ключом не восстанавливает дважды."""
		cid = await self.new_setup()
		command = uuid4()

		await self.spend(cid, {"mana": 6})  # mana = 4
		await self.recover(cid, "short_rest", request_id=command)  # +5 → 9
		after_repeat = await self.recover(cid, "short_rest", request_id=command)

		self.assertEqual(after_repeat["mana"], 9)
		self.assertEqual((await self.raw_values(cid))["mana"], 9)

		recover_rows = [row for row in await self.journal(cid) if row[1] == "recover"]
		self.assertEqual(recover_rows, [("mana", "recover", 5, command)])

	async def test_repeated_manual_edit_is_single(self):
		"""Повтор ручной правки с тем же ключом не создаёт второй записи журнала."""
		cid = await self.new_setup()
		command = uuid4()

		await self.set_value(cid, "mana", 3, request_id=command)
		after_repeat = await self.set_value(cid, "mana", 3, request_id=command)

		self.assertEqual(after_repeat["mana"], 3)

		manual_rows = [row for row in await self.journal(cid) if row[1] == "manual"]
		self.assertEqual(manual_rows, [("mana", "manual", -7, command)])

	# ---------- §15.2: конкурентный повтор ----------

	async def test_concurrent_repeat_with_same_key_spends_once(self):
		"""Два параллельных повтора одного ключа дают ровно одно списание.

		Вторая транзакция ждёт блокировку строки запасов, после фиксации
		первой видит запись журнала с этим ключом и возвращает её исход.
		"""
		cid = await self.new_setup()  # mana = 10
		command = uuid4()

		second_engine = create_async_engine(
			self.url,
			poolclass=NullPool,
			hide_parameters=True,
			isolation_level="READ COMMITTED",
			connect_args=self.new_connect_args(),
		)
		self.addAsyncCleanup(second_engine.dispose)
		second_sessions = async_sessionmaker(second_engine, expire_on_commit=False)

		results = await asyncio.gather(
			self._spend_on(self.sessions, cid, command),
			self._spend_on(second_sessions, cid, command),
		)

		self.assertEqual(results[0], results[1])
		self.assertEqual((await self.raw_values(cid))["mana"], 7)

		spend_rows = [row for row in await self.journal(cid) if row[1] == "spend"]
		self.assertEqual(len(spend_rows), 1)

	async def _spend_on(self, factory, character_id, command):
		async with factory.begin() as session:
			character = await session.get(Character, character_id)
			state = await resources.spend_resources(session, character, {"mana": 3}, request_id=command)

		return dict(state.values)["mana"]

	# ---------- уровень схемы ----------

	async def test_unique_index_blocks_duplicate_request_row(self):
		"""Индекс не даёт второй записи той же команды даже в обход сервиса."""
		cid = await self.new_setup()
		command = uuid4()

		await self.spend(cid, {"mana": 3}, request_id=command)

		from sqlalchemy.exc import IntegrityError

		with self.assertRaises(IntegrityError):
			async with self.sessions.begin() as session:
				await session.execute(
					text(
						"INSERT INTO sheet_resource_changes "
						"(character_sheet_id, character_id, code, reason_type, previous_value, value, delta, request_id) "
						"VALUES (NULL, :cid, 'mana', 'spend', 7, 4, -3, :request)"
					),
					{"cid": cid, "request": command},
				)

		# Отклонённая вставка не изменила запас.
		self.assertEqual((await self.raw_values(cid))["mana"], 7)


if __name__ == "__main__":
	unittest.main()
