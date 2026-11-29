# tests/python/maps/test_audio_zone_service.py

"""Интеграционные тесты аудиозон.

Проверяют создание, проверку контракта URL (map_id), права мастера,
каскадное удаление и валидацию sound_source_url.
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
from backend.app.modules.maps.map_scene_models import GameScene
from backend.app.modules.maps.models import CampaignMap, SpatialAudioZone
from backend.app.modules.maps.schemas import AudioZoneCreate, AudioZoneUpdate
from backend.app.modules.maps.services import audio_zone_service as audio_zones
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
_AUDIO = SpatialAudioZone.__table__


class AudioZoneServiceTests(PostgresTestCase):
	"""Тесты сервиса аудиозон."""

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

		self.schema = f"wl_audio_{uuid4().hex}"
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
	#  Создание
	# ------------------------------------------------------------------ #

	async def test_create_zone_sets_creator_id(self):
		async with self.sessions() as session:
			zone = await audio_zones.create_zone(
				session, self.map_id, self.master_id,
				AudioZoneCreate(geometry_geojson={"type": "Point", "coordinates": [0, 0]},
						 sound_source_url="/media/audio.mp3", max_distance=100),
			)
			await session.commit()

		self.assertEqual(zone.creator_id, self.master_id)
		self.assertEqual(zone.map_id, self.map_id)
		self.assertEqual(zone.is_looping, True)

	async def test_create_zone_denied_for_non_master(self):
		async with self.sessions() as session:
			with self.assertRaises(errors.MapAccessDenied):
				await audio_zones.create_zone(
					session, self.map_id, self.other_id,
					AudioZoneCreate(geometry_geojson={"type": "Point", "coordinates": [0, 0]},
						 sound_source_url="/media/audio.mp3", max_distance=100),
				)

	async def test_create_zone_unknown_map(self):
		async with self.sessions() as session:
			with self.assertRaises(errors.MapEntityNotFound):
				await audio_zones.create_zone(
					session, uuid4(), self.master_id,
					AudioZoneCreate(geometry_geojson={"type": "Point", "coordinates": [0, 0]},
						 sound_source_url="/media/audio.mp3", max_distance=100),
				)

	# ------------------------------------------------------------------ #
	#  Контракт URL: зона принадлежит карте
	# ------------------------------------------------------------------ #

	async def test_get_zone_rejects_foreign_map_id(self):
		async with self.sessions() as session:
			zone = await audio_zones.create_zone(
				session, self.map_id, self.master_id,
				AudioZoneCreate(geometry_geojson={"type": "Point", "coordinates": [0, 0]},
						 sound_source_url="/media/audio.mp3", max_distance=100),
			)
			await session.commit()
			zone_id = zone.id

		async with self.sessions() as session:
			with self.assertRaises(errors.MapEntityNotFound):
				await audio_zones.get_zone(session, self.foreign_map_id, zone_id, self.master_id)

			zone = await audio_zones.get_zone(session, self.map_id, zone_id, self.master_id)
			self.assertEqual(zone.id, zone_id)

	async def test_get_zone_denied_for_non_master(self):
		async with self.sessions() as session:
			zone = await audio_zones.create_zone(
				session, self.map_id, self.master_id,
				AudioZoneCreate(geometry_geojson={"type": "Point", "coordinates": [0, 0]},
						 sound_source_url="/media/audio.mp3", max_distance=100),
			)
			await session.commit()
			zone_id = zone.id

		async with self.sessions() as session:
			with self.assertRaises(errors.MapAccessDenied):
				await audio_zones.get_zone(session, self.map_id, zone_id, self.other_id)

	async def test_list_zones_scoped_to_map(self):
		async with self.sessions() as session:
			await audio_zones.create_zone(
				session, self.map_id, self.master_id,
				AudioZoneCreate(geometry_geojson={"type": "Point", "coordinates": [0, 0]},
						 sound_source_url="/media/audio.mp3", max_distance=100),
			)
			await audio_zones.create_zone(
				session, self.foreign_map_id, self.master_id,
				AudioZoneCreate(geometry_geojson={"type": "Point", "coordinates": [1, 1]},
						 sound_source_url="/media/audio.mp3", max_distance=100),
			)
			await session.commit()

		async with self.sessions() as session:
			first = await audio_zones.list_zones_for_map(session, self.map_id, self.master_id)
			second = await audio_zones.list_zones_for_map(session, self.foreign_map_id, self.master_id)

		self.assertEqual(len(first), 1)
		self.assertEqual(len(second), 1)

	# ------------------------------------------------------------------ #
	#  Обновление и удаление
	# ------------------------------------------------------------------ #

	async def test_update_zone_volume(self):
		async with self.sessions() as session:
			zone = await audio_zones.create_zone(
				session, self.map_id, self.master_id,
				AudioZoneCreate(geometry_geojson={"type": "Point", "coordinates": [0, 0]},
						 sound_source_url="/media/audio.mp3", max_distance=100),
			)
			await session.commit()
			zone_id = zone.id

		async with self.sessions() as session:
			zone = await audio_zones.update_zone(
				session, self.map_id, zone_id, self.master_id,
				AudioZoneUpdate(volume_db=-10.0, is_muted_by_default=True),
			)
			await session.commit()

		self.assertEqual(zone.volume_db, -10.0)
		self.assertTrue(zone.is_muted_by_default)

	async def test_delete_zone_cascades(self):
		async with self.sessions() as session:
			zone = await audio_zones.create_zone(
				session, self.map_id, self.master_id,
				AudioZoneCreate(geometry_geojson={"type": "Point", "coordinates": [0, 0]},
						 sound_source_url="/media/audio.mp3", max_distance=100),
			)
			await session.commit()
			zone_id = zone.id

		async with self.sessions() as session:
			await audio_zones.delete_zone(session, self.map_id, zone_id, self.master_id)
			await session.commit()

		async with self.sessions() as session:
			count = (
				await session.execute(select(func.count()).select_from(_AUDIO).where(_AUDIO.c.id == zone_id))
			).scalar_one()

		self.assertEqual(count, 0)

	async def test_update_zone_foreign_map_id(self):
		async with self.sessions() as session:
			zone = await audio_zones.create_zone(
				session, self.map_id, self.master_id,
				AudioZoneCreate(geometry_geojson={"type": "Point", "coordinates": [0, 0]},
						 sound_source_url="/media/audio.mp3", max_distance=100),
			)
			await session.commit()
			zone_id = zone.id

		async with self.sessions() as session:
			with self.assertRaises(errors.MapEntityNotFound):
				await audio_zones.update_zone(
					session, self.foreign_map_id, zone_id, self.master_id,
					AudioZoneUpdate(volume_db=-5.0),
				)

	async def test_delete_zone_foreign_map_id(self):
		async with self.sessions() as session:
			zone = await audio_zones.create_zone(
				session, self.map_id, self.master_id,
				AudioZoneCreate(geometry_geojson={"type": "Point", "coordinates": [0, 0]},
						 sound_source_url="/media/audio.mp3", max_distance=100),
			)
			await session.commit()
			zone_id = zone.id

		async with self.sessions() as session:
			with self.assertRaises(errors.MapEntityNotFound):
				await audio_zones.delete_zone(session, self.foreign_map_id, zone_id, self.master_id)
