# tests/python/catalog/test_lore_crud.py

"""Интеграционные тесты сервиса лора на PostgreSQL.

Проверяют видимость (публичные + собственные), уникальность slug в системе,
проверку родительской статьи и защиту от цикла, мягкое удаление и права.
"""

from __future__ import annotations

import os
import unittest
from uuid import uuid4

from sqlalchemy import insert, select, text
from sqlalchemy.engine import make_url
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.pool import NullPool

from backend.app.infrastructure.database.model_registry import configure_models

configure_models()

from backend.app.modules.catalog.errors import CatalogConflict, CatalogNotFound
from backend.app.modules.catalog.lore_schemas import LoreEntryCreate, LoreEntryUpdate
from backend.app.modules.catalog.lore_service import (
	create_lore_entry,
	delete_lore_entry,
	get_lore_entry,
	list_lore_entries,
	update_lore_entry,
)
from backend.app.modules.catalog.models.worldbuilding import LoreEntry
from backend.app.modules.game_systems.models.game_systems import GameSystem
from tests.python.rules.pg_support import (
	USER_INSERT_SQL,
	PostgresTestCase,
	apply_migrations,
	require_connection,
	system_values,
	user_values,
)


_GAME_SYSTEMS = GameSystem.__table__


class LoreCrudTests(PostgresTestCase):
	"""Тесты сервиса статей лора."""

	async def asyncSetUp(self):
		raw_url = os.environ.get("WORLDLOOM_RULES_TEST_URL")
		if not raw_url:
			raise unittest.SkipTest("Нет WORLDLOOM_RULES_TEST_URL")

		url = make_url(raw_url)
		if url.drivername != "postgresql+asyncpg":
			raise RuntimeError("Должен использоваться postgresql+asyncpg")
		if not url.database or not url.database.endswith(("_test", "_tests")):
			raise RuntimeError("Имя базы должно заканчиваться на _test или _tests")

		await require_connection(url)

		self.schema = f"wl_lore_{uuid4().hex}"
		self.owner_id = uuid4()
		self.other_id = uuid4()
		self.system_id = uuid4()
		self.other_system_id = uuid4()

		self.admin_engine = create_async_engine(url, poolclass=NullPool, hide_parameters=True)
		self.engine = None
		self.addAsyncCleanup(self.cleanup_database)

		async with self.admin_engine.begin() as connection:
			await connection.execute(text(f'CREATE SCHEMA "{self.schema}"'))

		self.engine = create_async_engine(
			url,
			poolclass=NullPool,
			hide_parameters=True,
			isolation_level="READ COMMITTED",
			connect_args={
				"server_settings": {
					"search_path": self.schema,
					"lock_timeout": "5000",
					"statement_timeout": "10000",
				}
			},
		)
		self.sessions = async_sessionmaker(self.engine, expire_on_commit=False)

		async with self.engine.begin() as connection:
			await connection.run_sync(apply_migrations)
			await connection.execute(USER_INSERT_SQL, user_values(self.owner_id))
			await connection.execute(USER_INSERT_SQL, user_values(self.other_id))
			await connection.execute(insert(_GAME_SYSTEMS).values(system_values(self.system_id)))
			await connection.execute(insert(_GAME_SYSTEMS).values(system_values(self.other_system_id)))

	async def cleanup_database(self):
		if self.engine is not None:
			await self.engine.dispose()

		try:
			async with self.admin_engine.begin() as connection:
				await connection.execute(text(f'DROP SCHEMA IF EXISTS "{self.schema}" CASCADE'))
		finally:
			await self.admin_engine.dispose()

	# ------------------------------------------------------------------ #
	#  Вспомогательные методы
	# ------------------------------------------------------------------ #

	async def _create(self, owner_id, *, system_id=None, visibility_scope="private",
					  entry_type="location", parent_entry_id=None, slug=None):
		async with self.sessions() as session:
			entry = await create_lore_entry(
				session,
				system_id or self.system_id,
				owner_id,
				LoreEntryCreate(
					title=f"Статья {uuid4().hex[:8]}",
					slug=slug or f"lore-{uuid4().hex}",
					content="Текст статьи.",
					entry_type=entry_type,
					parent_entry_id=parent_entry_id,
					visibility_scope=visibility_scope,
				),
			)
			await session.commit()
			return entry.id

	# ------------------------------------------------------------------ #
	#  Видимость
	# ------------------------------------------------------------------ #

	async def test_create_and_list(self):
		entry_id = await self._create(self.owner_id)

		async with self.sessions() as session:
			entries = await list_lore_entries(session, self.system_id, self.owner_id)

		self.assertEqual([e.id for e in entries], [entry_id])

	async def test_public_visible_to_other(self):
		entry_id = await self._create(self.owner_id, visibility_scope="public")

		async with self.sessions() as session:
			entries = await list_lore_entries(session, self.system_id, self.other_id)

		self.assertEqual([e.id for e in entries], [entry_id])

	async def test_private_hidden_from_other(self):
		await self._create(self.owner_id)

		async with self.sessions() as session:
			entries = await list_lore_entries(session, self.system_id, self.other_id)

		self.assertEqual(entries, [])

	async def test_private_not_found_by_direct_id(self):
		entry_id = await self._create(self.owner_id)

		async with self.sessions() as session:
			with self.assertRaises(CatalogNotFound):
				await get_lore_entry(session, entry_id, self.system_id, self.other_id)

	async def test_entry_of_other_system_not_listed(self):
		await self._create(self.owner_id, visibility_scope="public", system_id=self.other_system_id)

		async with self.sessions() as session:
			entries = await list_lore_entries(session, self.system_id, self.owner_id)

		self.assertEqual(entries, [])

	# ------------------------------------------------------------------ #
	#  Фильтры
	# ------------------------------------------------------------------ #

	async def test_filter_by_entry_type(self):
		await self._create(self.owner_id, entry_type="location")
		person = await self._create(self.owner_id, entry_type="person")

		async with self.sessions() as session:
			filtered = await list_lore_entries(session, self.system_id, self.owner_id, entry_type="person")

		self.assertEqual([e.id for e in filtered], [person])

	async def test_filter_by_parent(self):
		root = await self._create(self.owner_id)
		child = await self._create(self.owner_id, parent_entry_id=root)
		await self._create(self.owner_id)

		async with self.sessions() as session:
			children = await list_lore_entries(session, self.system_id, self.owner_id, parent_entry_id=root)

		self.assertEqual([e.id for e in children], [child])

	# ------------------------------------------------------------------ #
	#  Slug
	# ------------------------------------------------------------------ #

	async def test_duplicate_slug_rejected(self):
		await self._create(self.owner_id, slug="river-a")

		async with self.sessions() as session:
			with self.assertRaises(CatalogConflict):
				await create_lore_entry(
					session,
					self.system_id,
					self.owner_id,
					LoreEntryCreate(title="Другая", slug="river-a", content="Текст", entry_type="location"),
				)

	async def test_same_slug_in_other_system_allowed(self):
		await self._create(self.owner_id, slug="river-a")
		entry_id = await self._create(self.owner_id, slug="river-a", system_id=self.other_system_id)

		self.assertIsNotNone(entry_id)

	# ------------------------------------------------------------------ #
	#  Родитель и цикл
	# ------------------------------------------------------------------ #

	async def test_unknown_parent_rejected(self):
		async with self.sessions() as session:
			with self.assertRaises(CatalogNotFound):
				await create_lore_entry(
					session,
					self.system_id,
					self.owner_id,
					LoreEntryCreate(
						title="Сирота",
						slug=f"lore-{uuid4().hex}",
						content="Текст",
						entry_type="location",
						parent_entry_id=uuid4(),
					),
				)

	async def test_self_parent_rejected(self):
		entry_id = await self._create(self.owner_id)

		async with self.sessions() as session:
			with self.assertRaises(CatalogConflict):
				await update_lore_entry(
					session,
					entry_id,
					self.system_id,
					self.owner_id,
					LoreEntryUpdate(parent_entry_id=entry_id),
				)

	async def test_cycle_rejected(self):
		"""Нельзя вложить родителя в собственного потомка."""
		root = await self._create(self.owner_id)
		child = await self._create(self.owner_id, parent_entry_id=root)

		async with self.sessions() as session:
			with self.assertRaises(CatalogConflict):
				await update_lore_entry(
					session,
					root,
					self.system_id,
					self.owner_id,
					LoreEntryUpdate(parent_entry_id=child),
				)

	async def test_foreign_private_parent_rejected(self):
		parent = await self._create(self.other_id, visibility_scope="private")

		async with self.sessions() as session:
			with self.assertRaises(CatalogNotFound):
				await create_lore_entry(
					session,
					self.system_id,
					self.owner_id,
					LoreEntryCreate(
						title="Чужая вложенная",
						slug=f"lore-{uuid4().hex}",
						content="Текст",
						entry_type="location",
						parent_entry_id=parent,
					),
				)

	# ------------------------------------------------------------------ #
	#  Правка и удаление
	# ------------------------------------------------------------------ #

	async def test_update_own(self):
		entry_id = await self._create(self.owner_id)

		async with self.sessions() as session:
			entry = await update_lore_entry(
				session, entry_id, self.system_id, self.owner_id, LoreEntryUpdate(title="Новое название")
			)
			await session.commit()
			self.assertEqual(entry.title, "Новое название")

	async def test_update_foreign_rejected(self):
		entry_id = await self._create(self.owner_id, visibility_scope="public")

		async with self.sessions() as session:
			with self.assertRaises(CatalogConflict):
				await update_lore_entry(
					session, entry_id, self.system_id, self.other_id, LoreEntryUpdate(title="Чужое")
				)

	async def test_delete_soft(self):
		entry_id = await self._create(self.owner_id)

		async with self.sessions() as session:
			await delete_lore_entry(session, entry_id, self.system_id, self.owner_id)
			await session.commit()

		async with self.sessions() as session:
			with self.assertRaises(CatalogNotFound):
				await get_lore_entry(session, entry_id, self.system_id, self.owner_id)

			row = (
				await session.execute(select(LoreEntry.is_active).where(LoreEntry.id == entry_id))
			).scalar_one()
			self.assertFalse(row)

	async def test_delete_foreign_rejected(self):
		entry_id = await self._create(self.owner_id, visibility_scope="public")

		async with self.sessions() as session:
			with self.assertRaises(CatalogConflict):
				await delete_lore_entry(session, entry_id, self.system_id, self.other_id)


if __name__ == "__main__":
	unittest.main()
