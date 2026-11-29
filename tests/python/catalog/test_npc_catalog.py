# tests/python/catalog/test_npc_catalog.py

"""Интеграционные тесты каталога NPC и тегов на PostgreSQL.

Проверяют видимость записей, связь NPC с тегами, замену набора тегов
и запрет на изменение чужих записей.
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
from backend.app.modules.catalog.models.worldbuilding import NPCTag
from backend.app.modules.catalog.npc_schemas import NPCCreate, NPCUpdate
from backend.app.modules.catalog.npc_service import (
	build_npc_read,
	create_npc,
	create_npc_tag,
	delete_npc,
	get_npc,
	list_npc_tags_for_system,
	list_npcs_for_system,
	update_npc,
	update_npc_tag,
)
from backend.app.modules.catalog.npc_type_schemas import NPCTagCreate, NPCTagUpdate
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


class NpcCatalogTests(PostgresTestCase):
	"""Тесты сервиса каталога NPC и тегов."""

	async def asyncSetUp(self):
		raw_url = os.environ.get("WORLDLOOM_RULES_TEST_URL")
		if not raw_url:
			raise unittest.SkipTest("Нет WORLDLOOM_RULES_TEST_URL")

		url = make_url(raw_url)
		if url.drivername != "postgresql+asyncpg":
			raise RuntimeError("Должен использоваться postgresql+asyncpg")
		if not url.database or not url.database.endswith(("_test", "_tests")):
			raise RuntimeError("Имя базы должно оканчиваться на _test или _tests")

		await require_connection(url)

		self.schema = f"wl_npc_{uuid4().hex}"
		self.owner_id = uuid4()
		self.other_id = uuid4()
		self.system_id = uuid4()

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

	async def _create_tag(self, owner_id, *, visibility_scope="private", system_id=None, slug=None):
		async with self.sessions() as session:
			tag = await create_npc_tag(
				session,
				system_id or self.system_id,
				owner_id,
				NPCTagCreate(
					name=f"Тег {uuid4().hex[:8]}",
					slug=slug or f"tag-{uuid4().hex}",
					visibility_scope=visibility_scope,
				),
			)
			await session.commit()
			return tag.id

	async def _create_npc(self, owner_id, *, visibility_scope="private", tag_ids=None):
		async with self.sessions() as session:
			npc = await create_npc(
				session,
				self.system_id,
				owner_id,
				NPCCreate(
					name=f"NPC {uuid4().hex[:8]}",
					visibility_scope=visibility_scope,
					tag_ids=tag_ids or [],
				),
			)
			await session.commit()
			return npc.id

	# ------------------------------------------------------------------ #
	#  Теги в ответе NPC
	# ------------------------------------------------------------------ #

	async def test_create_npc_links_visible_tags(self):
		public_tag = await self._create_tag(self.other_id, visibility_scope="public")
		own_tag = await self._create_tag(self.owner_id)

		async with self.sessions() as session:
			npc = await get_npc(session, await self._create_npc(self.owner_id, tag_ids=[public_tag, own_tag]), self.system_id, self.owner_id)

		read = build_npc_read(npc, self.owner_id)
		self.assertEqual({tag.id for tag in read.tags}, {public_tag, own_tag})

	async def test_create_npc_rejects_foreign_private_tag(self):
		foreign_tag = await self._create_tag(self.other_id)

		async with self.sessions() as session:
			with self.assertRaises(CatalogNotFound):
				await create_npc(
					session,
					self.system_id,
					self.owner_id,
					NPCCreate(name="NPC", tag_ids=[foreign_tag]),
				)

	async def test_create_npc_rejects_unknown_tag(self):
		async with self.sessions() as session:
			with self.assertRaises(CatalogNotFound):
				await create_npc(
					session,
					self.system_id,
					self.owner_id,
					NPCCreate(name="NPC", tag_ids=[uuid4()]),
				)

	async def test_create_npc_rejects_tag_from_other_system(self):
		other_system = uuid4()

		async with self.engine.begin() as connection:
			await connection.execute(insert(_GAME_SYSTEMS).values(system_values(other_system)))

		foreign_tag = await self._create_tag(self.owner_id, system_id=other_system)

		async with self.sessions() as session:
			with self.assertRaises(CatalogNotFound):
				await create_npc(
					session,
					self.system_id,
					self.owner_id,
					NPCCreate(name="NPC", tag_ids=[foreign_tag]),
				)

	async def test_update_replaces_and_clears_tags(self):
		first = await self._create_tag(self.owner_id)
		second = await self._create_tag(self.owner_id)
		npc_id = await self._create_npc(self.owner_id, tag_ids=[first])

		async with self.sessions() as session:
			npc = await update_npc(session, npc_id, self.system_id, self.owner_id, NPCUpdate(tag_ids=[second]))
			await session.commit()
			read = build_npc_read(npc, self.owner_id)
			self.assertEqual([tag.id for tag in read.tags], [second])

			npc = await update_npc(session, npc_id, self.system_id, self.owner_id, NPCUpdate(tag_ids=[]))
			await session.commit()
			read = build_npc_read(npc, self.owner_id)
			self.assertEqual(read.tags, [])

	async def test_update_without_tag_ids_keeps_tags(self):
		tag_id = await self._create_tag(self.owner_id)
		npc_id = await self._create_npc(self.owner_id, tag_ids=[tag_id])

		async with self.sessions() as session:
			npc = await update_npc(session, npc_id, self.system_id, self.owner_id, NPCUpdate(name="Новое имя"))
			await session.commit()

		read = build_npc_read(npc, self.owner_id)
		self.assertEqual([tag.id for tag in read.tags], [tag_id])

	async def test_update_foreign_npc_denied(self):
		npc_id = await self._create_npc(self.owner_id)

		async with self.sessions() as session:
			with self.assertRaises(CatalogConflict):
				await update_npc(session, npc_id, self.system_id, self.other_id, NPCUpdate(name="Чужое имя"))

	# ------------------------------------------------------------------ #
	#  Видимость NPC и тегов
	# ------------------------------------------------------------------ #

	async def test_private_foreign_npc_hidden(self):
		npc_id = await self._create_npc(self.owner_id, visibility_scope="private")

		async with self.sessions() as session:
			with self.assertRaises(CatalogNotFound):
				await get_npc(session, npc_id, self.system_id, self.other_id)

			npcs = await list_npcs_for_system(session, self.system_id, self.other_id)
			self.assertEqual(npcs, [])

	async def test_public_npc_visible_to_others(self):
		npc_id = await self._create_npc(self.owner_id, visibility_scope="public")

		async with self.sessions() as session:
			npc = await get_npc(session, npc_id, self.system_id, self.other_id)
			self.assertEqual(npc.id, npc_id)

	async def test_foreign_private_tag_hidden_in_npc_read(self):
		npc_id = await self._create_npc(self.owner_id, visibility_scope="public")
		private_tag = await self._create_tag(self.owner_id)

		async with self.sessions() as session:
			await update_npc(session, npc_id, self.system_id, self.owner_id, NPCUpdate(tag_ids=[private_tag]))
			await session.commit()

		async with self.sessions() as session:
			npc = await get_npc(session, npc_id, self.system_id, self.other_id)
			read_other = build_npc_read(npc, self.other_id)
			self.assertEqual(read_other.tags, [])

			npc = await get_npc(session, npc_id, self.system_id, self.owner_id)
			read_owner = build_npc_read(npc, self.owner_id)
			self.assertEqual([tag.id for tag in read_owner.tags], [private_tag])

	async def test_list_tags_respects_visibility(self):
		public_tag = await self._create_tag(self.owner_id, visibility_scope="public")
		private_tag = await self._create_tag(self.owner_id)

		async with self.sessions() as session:
			visible = await list_npc_tags_for_system(session, self.system_id, self.other_id)
			self.assertEqual([tag.id for tag in visible], [public_tag])

			own = await list_npc_tags_for_system(session, self.system_id, self.owner_id)
			self.assertEqual({tag.id for tag in own}, {public_tag, private_tag})

	async def test_deleted_tag_hidden_from_list(self):
		tag_id = await self._create_tag(self.owner_id)

		async with self.sessions() as session:
			tag = await session.get(NPCTag, tag_id)
			tag.is_active = False
			await session.commit()

		async with self.sessions() as session:
			tags = await list_npc_tags_for_system(session, self.system_id, self.owner_id)
			self.assertEqual(tags, [])

	# ------------------------------------------------------------------ #
	#  Удаление и конфликты
	# ------------------------------------------------------------------ #

	async def test_delete_npc_soft_hides_from_list(self):
		npc_id = await self._create_npc(self.owner_id, visibility_scope="public")

		async with self.sessions() as session:
			await delete_npc(session, npc_id, self.system_id, self.owner_id)
			await session.commit()

		async with self.sessions() as session:
			npcs = await list_npcs_for_system(session, self.system_id, self.owner_id)
			self.assertEqual(npcs, [])

			with self.assertRaises(CatalogNotFound):
				await get_npc(session, npc_id, self.system_id, self.owner_id)

	async def test_tag_slug_conflict(self):
		slug = f"tag-{uuid4().hex}"
		await self._create_tag(self.owner_id, slug=slug)

		async with self.sessions() as session:
			with self.assertRaises(CatalogConflict):
				await create_npc_tag(
					session,
					self.system_id,
					self.other_id,
					NPCTagCreate(name="Другой", slug=slug, visibility_scope="public"),
				)

	async def test_update_foreign_tag_denied(self):
		tag_id = await self._create_tag(self.owner_id)

		async with self.sessions() as session:
			with self.assertRaises(CatalogConflict):
				await update_npc_tag(session, tag_id, self.system_id, self.other_id, NPCTagUpdate(name="Чужое"))
