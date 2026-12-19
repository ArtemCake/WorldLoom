# tests/python/maps/test_scene_service.py

"""Интеграционные тесты сцен на карте.

Проверяют создание сцены с game_id из карты, проверку контракта URL
(map_id), права мастера и каскадное удаление с токенами.
"""

from __future__ import annotations

import os
import unittest
from uuid import uuid4

from sqlalchemy import func, insert, select, text
from sqlalchemy.engine import make_url
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.pool import NullPool

from backend.app.infrastructure.database.model_registry import configure_models

configure_models()

from backend.app.modules.game_systems.models.game_systems import GameSystem
from backend.app.modules.games.models.lobby import Game
from backend.app.modules.maps import errors
from backend.app.modules.maps.map_scene_models import GameScene, SceneToken
from backend.app.modules.maps.models import CampaignMap
from backend.app.modules.maps.scene_schemas import (
	SceneCreate,
	SceneHexVisibilityUpdate,
	SceneTokenCreate,
	SceneTokenUpdate,
	SceneUpdate,
)
from backend.app.modules.maps.services import scene_service as scenes
from tests.python.rules.pg_support import (
	USER_INSERT_SQL,
	PostgresTestCase,
	apply_migrations,
	require_connection,
	system_values,
	user_values,
)


_GAME_SYSTEMS = GameSystem.__table__
_GAMES = Game.__table__
_MAPS = CampaignMap.__table__
_SCENES = GameScene.__table__
_TOKENS = SceneToken.__table__


class SceneServiceTests(PostgresTestCase):
	"""Тесты сервиса сцен и токенов."""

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

		self.schema = f"wl_scene_{uuid4().hex}"
		self.master_id = uuid4()
		self.other_id = uuid4()
		self.system_id = uuid4()
		self.game_id = uuid4()
		self.map_id = uuid4()
		self.foreign_map_id = uuid4()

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
			await connection.execute(USER_INSERT_SQL, user_values(self.master_id))
			await connection.execute(USER_INSERT_SQL, user_values(self.other_id))
			await connection.execute(insert(_GAME_SYSTEMS).values(system_values(self.system_id)))
			await connection.execute(
				insert(_GAMES).values(
					id=self.game_id,
					system_id=self.system_id,
					master_id=self.master_id,
					title=f"Игра {uuid4().hex[:8]}",
					status="active",
					privacy_level="private",
				)
			)
			await connection.execute(
				insert(_MAPS).values(
					id=self.map_id,
					game_id=self.game_id,
					title="Карта",
					map_type="hex",
					fog_of_war_enabled=True,
					is_active_in_session=True,
				)
			)
			await connection.execute(
				insert(_MAPS).values(
					id=self.foreign_map_id,
					game_id=self.game_id,
					title="Вторая карта",
					map_type="hex",
					fog_of_war_enabled=True,
					is_active_in_session=False,
				)
			)

	async def cleanup_database(self):
		if self.engine is not None:
			await self.engine.dispose()

		try:
			async with self.admin_engine.begin() as connection:
				await connection.execute(text(f'DROP SCHEMA IF EXISTS "{self.schema}" CASCADE'))
		finally:
			await self.admin_engine.dispose()

	# ------------------------------------------------------------------ #
	#  Создание сцены
	# ------------------------------------------------------------------ #

	async def test_create_scene_sets_game_id_from_map(self):
		async with self.sessions() as session:
			scene = await scenes.create_scene(
				session, self.map_id, self.master_id, SceneCreate(title="Пещера")
			)
			await session.commit()

		self.assertEqual(scene.game_id, self.game_id)
		self.assertEqual(scene.map_id, self.map_id)
		self.assertFalse(scene.is_active)

	async def test_create_scene_denied_for_non_master(self):
		async with self.sessions() as session:
			with self.assertRaises(errors.MapAccessDenied):
				await scenes.create_scene(
					session, self.map_id, self.other_id, SceneCreate(title="Чужая")
				)

	async def test_create_scene_unknown_map(self):
		async with self.sessions() as session:
			with self.assertRaises(errors.MapEntityNotFound):
				await scenes.create_scene(
					session, uuid4(), self.master_id, SceneCreate(title="Нет карты")
				)

	# ------------------------------------------------------------------ #
	#  Контракт URL: сцена принадлежит карте
	# ------------------------------------------------------------------ #

	async def test_get_scene_rejects_foreign_map_id(self):
		async with self.sessions() as session:
			scene = await scenes.create_scene(
				session, self.map_id, self.master_id, SceneCreate(title="Пещера")
			)
			await session.commit()
			scene_id = scene.id

		async with self.sessions() as session:
			with self.assertRaises(errors.MapEntityNotFound):
				await scenes.get_scene(session, scene_id, self.master_id, self.foreign_map_id)

			scene = await scenes.get_scene(session, scene_id, self.master_id, self.map_id)
			self.assertEqual(scene.id, scene_id)

	async def test_get_scene_denied_for_non_master(self):
		async with self.sessions() as session:
			scene = await scenes.create_scene(
				session, self.map_id, self.master_id, SceneCreate(title="Пещера")
			)
			await session.commit()
			scene_id = scene.id

		async with self.sessions() as session:
			with self.assertRaises(errors.MapAccessDenied):
				await scenes.get_scene(session, scene_id, self.other_id, self.map_id)

	async def test_list_scenes_scoped_to_map(self):
		async with self.sessions() as session:
			await scenes.create_scene(session, self.map_id, self.master_id, SceneCreate(title="Первая"))
			await scenes.create_scene(session, self.foreign_map_id, self.master_id, SceneCreate(title="Вторая"))
			await session.commit()

		async with self.sessions() as session:
			first = await scenes.list_scenes_for_map(session, self.map_id, self.master_id)
			second = await scenes.list_scenes_for_map(session, self.foreign_map_id, self.master_id)

		self.assertEqual([scene.title for scene in first], ["Первая"])
		self.assertEqual([scene.title for scene in second], ["Вторая"])

	# ------------------------------------------------------------------ #
	#  Обновление и удаление
	# ------------------------------------------------------------------ #

	async def test_update_scene_title_and_activity(self):
		async with self.sessions() as session:
			scene = await scenes.create_scene(
				session, self.map_id, self.master_id, SceneCreate(title="Старое")
			)
			await session.commit()
			scene_id = scene.id

		async with self.sessions() as session:
			scene = await scenes.update_scene(
				session, scene_id, self.master_id, SceneUpdate(title="Новое", is_active=True), self.map_id
			)
			await session.commit()

		self.assertEqual(scene.title, "Новое")
		self.assertTrue(scene.is_active)

	async def test_delete_scene_removes_tokens(self):
		async with self.sessions() as session:
			scene = await scenes.create_scene(
				session, self.map_id, self.master_id, SceneCreate(title="С токеном")
			)
			await session.commit()
			scene_id = scene.id

			await scenes.create_scene_token(
				session,
				scene_id,
				self.master_id,
				SceneTokenCreate(image_url="/media/token.png", grid_x=1, grid_y=2),
				self.map_id,
			)
			await session.commit()

		async with self.sessions() as session:
			await scenes.delete_scene(session, scene_id, self.master_id, self.map_id)
			await session.commit()

		async with self.sessions() as session:
			scenes_left = (
				await session.execute(select(func.count()).select_from(_SCENES).where(_SCENES.c.id == scene_id))
			).scalar_one()
			tokens_left = (
				await session.execute(select(func.count()).select_from(_TOKENS).where(_TOKENS.c.scene_id == scene_id))
			).scalar_one()

		self.assertEqual(scenes_left, 0)
		self.assertEqual(tokens_left, 0)

	# ------------------------------------------------------------------ #
	#  Токены сцены
	# ------------------------------------------------------------------ #

	async def test_create_token_sets_owner_to_master(self):
		async with self.sessions() as session:
			scene = await scenes.create_scene(
				session, self.map_id, self.master_id, SceneCreate(title="Сцена")
			)
			await session.commit()
			scene_id = scene.id

			token = await scenes.create_scene_token(
				session,
				scene_id,
				self.master_id,
				SceneTokenCreate(image_url="/media/hero.png", grid_x=0, grid_y=0, hp_current=10, hp_max=12),
				self.map_id,
			)
			await session.commit()

		self.assertEqual(token.owner_id, self.master_id)
		self.assertEqual(token.hp_current, 10)
		self.assertEqual(token.hp_max, 12)

	async def test_update_token_fields(self):
		async with self.sessions() as session:
			scene = await scenes.create_scene(
				session, self.map_id, self.master_id, SceneCreate(title="Сцена")
			)
			await session.commit()
			scene_id = scene.id

			token = await scenes.create_scene_token(
				session,
				scene_id,
				self.master_id,
				SceneTokenCreate(image_url="/media/hero.png", grid_x=0, grid_y=0),
				self.map_id,
			)
			await session.commit()
			token_id = token.id

		async with self.sessions() as session:
			token = await scenes.update_scene_token(
				session,
				token_id,
				scene_id,
				self.master_id,
				SceneTokenUpdate(grid_x=3, hp_current=4, is_visible_to_players=False),
				self.map_id,
			)
			await session.commit()

		self.assertEqual(token.grid_x, 3)
		self.assertEqual(token.hp_current, 4)
		self.assertFalse(token.is_visible_to_players)

	async def test_token_from_other_scene_not_found(self):
		async with self.sessions() as session:
			first = await scenes.create_scene(
				session, self.map_id, self.master_id, SceneCreate(title="Первая")
			)
			second = await scenes.create_scene(
				session, self.map_id, self.master_id, SceneCreate(title="Вторая")
			)
			await session.commit()

			token = await scenes.create_scene_token(
				session,
				first.id,
				self.master_id,
				SceneTokenCreate(image_url="/media/hero.png", grid_x=0, grid_y=0),
				self.map_id,
			)
			await session.commit()
			token_id, first_id, second_id = token.id, first.id, second.id

		async with self.sessions() as session:
			with self.assertRaises(errors.MapEntityNotFound):
				await scenes.update_scene_token(
					session, token_id, second_id, self.master_id, SceneTokenUpdate(grid_x=1), self.map_id
				)

			with self.assertRaises(errors.MapEntityNotFound):
				await scenes.delete_scene_token(session, token_id, second_id, self.master_id, self.map_id)

	# ------------------------------------------------------------------ #
	#  Туман войны
	# ------------------------------------------------------------------ #

	async def test_hex_visibility_upsert(self):
		async with self.sessions() as session:
			scene = await scenes.create_scene(
				session, self.map_id, self.master_id, SceneCreate(title="Сцена")
			)
			await session.commit()
			scene_id = scene.id

		hex_id = uuid4()

		# Гекс не требуется: FK на map_hexes, поэтому берём существующий слой и гекс.
		async with self.engine.begin() as connection:
			layer_id = uuid4()
			await connection.execute(
				text(
					"INSERT INTO map_layers (id, map_id, name, z_index, opacity, is_visible, layer_type) "
					"VALUES (:id, :map_id, 'Слой', 0, 1.0, true, 'vector_tiles')"
				),
				{"id": layer_id, "map_id": self.map_id},
			)
			await connection.execute(
				text(
					"INSERT INTO map_hexes (id, layer_id, axial_q, axial_r, h3_index, elevation, "
					"is_visible_to_players, explored_by_players) "
					"VALUES (:id, :layer_id, 0, 0, :h3, 0, false, false)"
				),
				{"id": hex_id, "layer_id": layer_id, "h3": f"h3-{uuid4().hex[:10]}"},
			)

		async with self.sessions() as session:
			entry = await scenes.update_scene_hex_visibility(
				session,
				scene_id,
				hex_id,
				self.master_id,
				SceneHexVisibilityUpdate(is_visible_to_players=True, explored_by_players=True),
				self.map_id,
			)
			await session.commit()

		self.assertTrue(entry.is_visible_to_players)
		self.assertTrue(entry.explored_by_players)

		async with self.sessions() as session:
			entry = await scenes.update_scene_hex_visibility(
				session,
				scene_id,
				hex_id,
				self.master_id,
				SceneHexVisibilityUpdate(is_visible_to_players=False),
				self.map_id,
			)
			await session.commit()

			entries = await scenes.get_scene_hex_visibility(session, scene_id, self.master_id, self.map_id)

		self.assertFalse(entry.is_visible_to_players)
		self.assertEqual(len(entries), 1)

	# ------------------------------------------------------------------ #
	#  ПР-19: две сцены на одной карте — независимость
	# ------------------------------------------------------------------ #

	async def test_token_state_is_independent_between_scenes(self):
		"""Высота и подменные поля токенов двух сцен одной карты независимы.

		Один и тот же герой размещён на обеих сценах: высота, позиция,
		условия и видимость — у каждой сцены свой набор (ТЗ §14, ПР-19/20).
		"""
		async with self.sessions() as session:
			first = await scenes.create_scene(
				session, self.map_id, self.master_id, SceneCreate(title="Зал")
			)
			second = await scenes.create_scene(
				session, self.map_id, self.master_id, SceneCreate(title="Крыша")
			)
			await session.commit()
			first_id, second_id = first.id, second.id

			first_token = await scenes.create_scene_token(
				session,
				first_id,
				self.master_id,
				SceneTokenCreate(image_url="/media/hero.png", grid_x=1, grid_y=1, elevation=0, hp_current=10, hp_max=12),
				self.map_id,
			)
			await scenes.create_scene_token(
				session,
				second_id,
				self.master_id,
				SceneTokenCreate(image_url="/media/hero.png", grid_x=4, grid_y=7, elevation=3, hp_current=5, hp_max=9),
				self.map_id,
			)
			await session.commit()
			first_token_id = first_token.id

		async with self.sessions() as session:
			await scenes.update_scene_token(
				session,
				first_token_id,
				first_id,
				self.master_id,
				SceneTokenUpdate(
					elevation=9, grid_x=8, grid_y=8, hp_current=1,
					conditions_json={"burning": 2}, is_visible_to_players=False,
				),
				self.map_id,
			)
			await session.commit()

		async with self.sessions() as session:
			first_left = await scenes.list_scene_tokens(session, first_id, self.master_id, self.map_id)
			second_left = await scenes.list_scene_tokens(session, second_id, self.master_id, self.map_id)

		self.assertEqual(len(first_left), 1)
		self.assertEqual(len(second_left), 1)
		self.assertEqual(first_left[0].elevation, 9)
		self.assertEqual(first_left[0].grid_x, 8)
		self.assertEqual(first_left[0].conditions_json, {"burning": 2})
		self.assertFalse(first_left[0].is_visible_to_players)

		# Вторая сцена не тронута: высота, позиция, условия и видимость прежние.
		self.assertEqual(second_left[0].elevation, 3)
		self.assertEqual(second_left[0].grid_x, 4)
		self.assertEqual(second_left[0].conditions_json, {})
		self.assertTrue(second_left[0].is_visible_to_players)

	async def test_fog_settings_are_independent_between_scenes(self):
		"""Подменное поле сцены (fog_settings_json) не перетекает между сценами."""
		async with self.sessions() as session:
			first = await scenes.create_scene(
				session, self.map_id, self.master_id, SceneCreate(title="Первая")
			)
			second = await scenes.create_scene(
				session, self.map_id, self.master_id, SceneCreate(title="Вторая")
			)
			await session.commit()
			first_id, second_id = first.id, second.id

			await scenes.update_scene(
				session,
				first_id,
				self.master_id,
				SceneUpdate(fog_settings_json={"radius": 5, "reveal": ["hex"]}),
				self.map_id,
			)
			await session.commit()

		async with self.sessions() as session:
			first_left = await scenes.get_scene(session, first_id, self.master_id, self.map_id)
			second_left = await scenes.get_scene(session, second_id, self.master_id, self.map_id)

		self.assertEqual(first_left.fog_settings_json, {"radius": 5, "reveal": ["hex"]})
		self.assertEqual(second_left.fog_settings_json, {})

	async def test_hex_visibility_is_independent_between_scenes(self):
		"""Туман одной сцены не раскрывается в другой (ТЗ §14, ПР-19)."""
		async with self.sessions() as session:
			first = await scenes.create_scene(
				session, self.map_id, self.master_id, SceneCreate(title="Первая")
			)
			second = await scenes.create_scene(
				session, self.map_id, self.master_id, SceneCreate(title="Вторая")
			)
			await session.commit()
			first_id, second_id = first.id, second.id

		hex_id = uuid4()
		async with self.engine.begin() as connection:
			layer_id = uuid4()
			await connection.execute(
				text(
					"INSERT INTO map_layers (id, map_id, name, z_index, opacity, is_visible, layer_type) "
					"VALUES (:id, :map_id, 'Слой', 0, 1.0, true, 'vector_tiles')"
				),
				{"id": layer_id, "map_id": self.map_id},
			)
			await connection.execute(
				text(
					"INSERT INTO map_hexes (id, layer_id, axial_q, axial_r, h3_index, elevation, "
					"is_visible_to_players, explored_by_players) "
					"VALUES (:id, :layer_id, 0, 0, :h3, 0, false, false)"
				),
				{"id": hex_id, "layer_id": layer_id, "h3": f"h3-{uuid4().hex[:10]}"},
			)

		async with self.sessions() as session:
			await scenes.update_scene_hex_visibility(
				session,
				first_id,
				hex_id,
				self.master_id,
				SceneHexVisibilityUpdate(is_visible_to_players=True, explored_by_players=True),
				self.map_id,
			)
			await session.commit()

		async with self.sessions() as session:
			first_entries = await scenes.get_scene_hex_visibility(session, first_id, self.master_id, self.map_id)
			second_entries = await scenes.get_scene_hex_visibility(session, second_id, self.master_id, self.map_id)

		self.assertEqual(len(first_entries), 1)
		self.assertTrue(first_entries[0].is_visible_to_players)
		self.assertEqual(second_entries, [])
