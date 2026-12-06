# tests/python/rules/test_migration_downgrade.py

"""Обратимость ревизий схемы: каждая снимается, новая — без потерь.

Порядок работы со схемой (§26.3): перед релизом миграции прогоняются на
копии базы, поэтому релиз не должен упираться в ревизию, которую нельзя
снять. Проверяются два свойства.

1. Каждая ревизия определяет и ``upgrade``, и ``downgrade`` — иначе
   откат на копию базы физически невозможен.
2. Миграция ключа идемпотентности (§15.2) делает обратимый круг:
   ``upgrade`` → ``downgrade`` → ``upgrade``. Колонка и частичный
   уникальный индекс после второго ``upgrade`` восстанавливаются, а
   снятие колонки не задевает соседние таблицы и триггеры защиты
   публикаций.

Откат переноса rulebook проверяется отдельно — в
``test_migrate_system_rulebook.py`` (ПР-47).
"""

from __future__ import annotations

import os
import unittest
from pathlib import Path
from uuid import uuid4

from sqlalchemy import text
from sqlalchemy.engine import make_url
from sqlalchemy.ext.asyncio import create_async_engine
from sqlalchemy.pool import NullPool

from tests.python.rules.pg_support import (
	MIGRATIONS_DIR,
	USER_INSERT_SQL,
	PostgresTestCase,
	_load_migration,
	apply_migrations,
	require_connection,
	user_values,
)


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


REQUEST_MIGRATION = "e6f3a8c1d942_add_resource_change_request_id.py"
# MIGRATIONS_DIR — корень Alembic (env.py), ревизии лежат в versions/
VERSIONS_DIR = Path(MIGRATIONS_DIR) / "versions"


class MigrationRevisionContractTests(unittest.TestCase):
	"""Каждая ревизия обязана уметь и накатываться, и сниматься."""

	def revisions(self):
		names = sorted(p.name for p in VERSIONS_DIR.glob("*.py"))
		self.assertTrue(names, "Каталог миграций пуст — тест ничего не проверяет")
		return names

	def test_every_revision_defines_upgrade_and_downgrade(self):
		broken = []

		for name in self.revisions():
			module = _load_migration(VERSIONS_DIR / name)

			for hook in ("upgrade", "downgrade"):
				if not callable(getattr(module, hook, None)):
					broken.append(f"{name}:{hook}")

		self.assertEqual(broken, [], f"Ревизии без обратимой части: {broken}")

	def test_revision_identifiers_are_unique(self):
		identifiers = [getattr(_load_migration(VERSIONS_DIR / name), "revision") for name in self.revisions()]

		self.assertEqual(len(identifiers), len(set(identifiers)), "Повтор идентификатора ломает цепочку ревизий")


class ResourceRequestIdMigrationTests(PostgresTestCase):
	"""Круг upgrade → downgrade → upgrade для ключа идемпотентности."""

	async def asyncSetUp(self):
		url = database_url()
		await require_connection(url)

		self.schema = f"wl_p47_{uuid4().hex}"
		self.engine = None
		self.admin_engine = create_async_engine(url, poolclass=NullPool, hide_parameters=True)
		self.addAsyncCleanup(self.cleanup_database)

		async with self.admin_engine.begin() as connection:
			await connection.execute(text(f'CREATE SCHEMA "{self.schema}"'))

		self.engine = create_async_engine(
			url,
			poolclass=NullPool,
			hide_parameters=True,
			connect_args={"server_settings": {"search_path": self.schema, "lock_timeout": "5000", "statement_timeout": "10000"}},
		)

		async with self.engine.begin() as connection:
			await connection.run_sync(apply_migrations)

	async def cleanup_database(self):
		if self.engine is not None:
			await self.engine.dispose()

		try:
			async with self.admin_engine.begin() as connection:
				await connection.execute(text(f'DROP SCHEMA IF EXISTS "{self.schema}" CASCADE'))
		finally:
			await self.admin_engine.dispose()

	# ---------- наблюдения ----------

	async def has_column(self, column: str) -> bool:
		async with self.engine.connect() as connection:
			row = (
				await connection.execute(
					text(
						"SELECT 1 FROM information_schema.columns "
						"WHERE table_schema = current_schema() AND table_name = 'sheet_resource_changes' "
						"AND column_name = :column"
					),
					{"column": column},
				)
			).scalar_one_or_none()

		return row is not None

	async def has_index(self, index: str) -> bool:
		async with self.engine.connect() as connection:
			row = (
				await connection.execute(
					text(
						"SELECT 1 FROM pg_indexes WHERE schemaname = current_schema() AND indexname = :index"
					),
					{"index": index},
				)
			).scalar_one_or_none()

		return row is not None

	async def trigger_names(self) -> list[str]:
		"""Имена триггеров схемы: откат миграции не должен их трогать."""
		async with self.engine.connect() as connection:
			rows = (
				await connection.execute(
					text(
						"SELECT t.tgname FROM pg_trigger t "
						"JOIN pg_class c ON c.oid = t.tgrelid "
						"JOIN pg_namespace n ON n.oid = c.relnamespace "
						"WHERE n.nspname = current_schema() AND NOT t.tgisinternal "
						"ORDER BY t.tgname"
					)
				)
			).scalars().all()

		return list(rows)

	async def run_hook(self, hook: str) -> None:
		"""Выполнить upgrade/downgrade ревизии в той же схеме."""
		from alembic.migration import MigrationContext
		from alembic.operations import Operations

		def run(connection):
			context = MigrationContext.configure(connection)

			with Operations.context(context):
				getattr(_load_migration(VERSIONS_DIR / REQUEST_MIGRATION), hook)()

		async with self.engine.begin() as connection:
			await connection.run_sync(run)

	# ---------- проверки ----------

	async def test_upgrade_created_column_and_partial_index(self):
		self.assertTrue(await self.has_column("request_id"))
		self.assertTrue(await self.has_index("uq_sheet_resource_changes_request"))

	async def test_downgrade_and_reupgrade_round_trip(self):
		"""Снятие миграции убирает колонку и индекс, повтор накатывает их обратно."""
		triggers_before = await self.trigger_names()
		self.assertTrue(triggers_before, "Ожидались триггеры защиты публикаций в накатанной схеме")

		await self.run_hook("downgrade")

		self.assertFalse(await self.has_column("request_id"))
		self.assertFalse(await self.has_index("uq_sheet_resource_changes_request"))

		await self.run_hook("upgrade")

		self.assertTrue(await self.has_column("request_id"))
		self.assertTrue(await self.has_index("uq_sheet_resource_changes_request"))
		# Круг миграции ключа не задевает триггеры защиты публикаций.
		self.assertEqual(await self.trigger_names(), triggers_before)

	async def test_journal_table_survives_round_trip(self):
		"""Откат ключа не трогает сам журнал причин и его записи."""
		character_id = uuid4()
		owner_id = uuid4()

		async with self.engine.begin() as connection:
			await connection.execute(USER_INSERT_SQL, user_values(owner_id))
			await connection.execute(
				text("INSERT INTO characters (id, user_id, name, revision) VALUES (:cid, :uid, :name, 1)"),
				{"cid": character_id, "uid": owner_id, "name": "Персонаж"},
			)
			# owner_key вычисляется из владельца, поэтому его в INSERT нет.
			await connection.execute(
				text(
					"INSERT INTO sheet_resource_changes "
					"(id, character_sheet_id, character_id, code, reason_type, previous_value, value, delta) "
					"VALUES (:id, NULL, :cid, 'mana', 'init', 0, 10, 10)"
				),
				{"id": uuid4(), "cid": character_id},
			)

		await self.run_hook("downgrade")
		await self.run_hook("upgrade")

		async with self.engine.connect() as connection:
			codes = (
				await connection.execute(text("SELECT code FROM sheet_resource_changes"))
			).scalars().all()
			request_is_null = (
				await connection.execute(
					text("SELECT request_id IS NULL FROM sheet_resource_changes")
				)
			).scalar_one()

		self.assertEqual(list(codes), ["mana"], "Запись журнала причин потеряна при круге миграции")
		self.assertTrue(request_is_null, "После повторной накатки ключ идемпотентности обязан быть NULL")


if __name__ == "__main__":
	unittest.main()
