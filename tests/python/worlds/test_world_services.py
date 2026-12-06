# tests/python/worlds/test_world_services.py

"""Мир как отдельная сущность и его связь с играми (ТЗ §5).

Проверяет на PostgreSQL:
- мир без привязки совместим с любой системой, мир чужой системы отклоняется;
- несколько игр используют один мир;
- ваншот вправе не иметь мира, мир можно снять с игры;
- привязку используемого мира нельзя сменить или снять;
- архивирование мира блокирует новые подключения, но не трогает прежние игры;
- фильтры каталога (система, миры без привязки, поиск) и видимость карточек;
- удаление системы с закрепленным за ней миром блокируется.
"""

from __future__ import annotations
import os
import unittest
from types import SimpleNamespace
from uuid import uuid4

from sqlalchemy import insert, make_url, select, text
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.pool import NullPool

from backend.app.infrastructure.database.model_registry import configure_models

configure_models()

from backend.app.modules.game_systems.errors import GameSystemDeletionBlocked
from backend.app.modules.game_systems.models.game_systems import GameSystem
from backend.app.modules.game_systems.services.delete_service import delete_game_system
from backend.app.modules.games import errors as game_errors
from backend.app.modules.games.models.lobby import Game
from backend.app.modules.games.schemas.lobby import GameCreate, GameUpdate
from backend.app.modules.games.services import lobby_service
from backend.app.modules.worlds import errors as world_errors
from backend.app.modules.worlds import service as world_service
from backend.app.modules.worlds.models.world import World
from tests.python.rules.pg_support import (
    USER_INSERT_SQL,
    PostgresTestCase,
    apply_migrations,
    require_connection,
    system_values,
    user_values,
)


_GAMES = Game.__table__
_SYSTEMS = GameSystem.__table__
_WORLDS = World.__table__


def database_url():
    raw = os.environ.get("WORLDLOOM_RULES_TEST_URL")
    if not raw:
        raise unittest.SkipTest("WORLDLOOM_RULES_TEST_URL not set")

    url = make_url(raw)
    if url.drivername != "postgresql+asyncpg":
        raise RuntimeError("driver must be postgresql+asyncpg")
    if not url.database or not url.database.endswith(("_test", "_tests")):
        raise RuntimeError("database name must end with _test or _tests")
    return url


database_url.__test__ = False


class CompatibilityTests(unittest.TestCase):
    """Чистая логика совместимости мира с системой — без БД."""

    def test_unassigned_world_fits_any_system(self):
        world = SimpleNamespace(system_id=None)
        self.assertEqual(world_service.compatibility(world, uuid4()), "unassigned")
        world_service.assert_compatible(world, uuid4())

    def test_matching_system_is_compatible(self):
        system_id = uuid4()
        world = SimpleNamespace(system_id=system_id)
        self.assertEqual(world_service.compatibility(world, system_id), "compatible")
        world_service.assert_compatible(world, system_id)

    def test_other_system_is_incompatible(self):
        world = SimpleNamespace(system_id=uuid4())
        self.assertEqual(world_service.compatibility(world, uuid4()), "incompatible")

        with self.assertRaises(world_errors.WorldIncompatible):
            world_service.assert_compatible(world, uuid4())


class WorldServicesTests(PostgresTestCase):
    """Миры, их видимость и закрепление за играми на PostgreSQL."""

    async def asyncSetUp(self):
        url = database_url()
        await require_connection(url)

        self.schema = f"wl_worlds_{uuid4().hex}"
        self.owner_id = uuid4()
        self.stranger_id = uuid4()
        self.system_a = uuid4()
        self.system_b = uuid4()

        self.admin_engine = create_async_engine(url, poolclass=NullPool, hide_parameters=True)
        self.engine = None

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
            await connection.execute(USER_INSERT_SQL, [
                user_values(self.owner_id),
                user_values(self.stranger_id),
            ])
            await connection.execute(insert(_SYSTEMS), [
                system_values(self.system_a),
                system_values(self.system_b),
            ])

    async def asyncTearDown(self):
        if self.engine is not None:
            await self.engine.dispose()

        async with self.admin_engine.begin() as connection:
            await connection.execute(text(f'DROP SCHEMA IF EXISTS "{self.schema}" CASCADE'))

        await self.admin_engine.dispose()

    async def _create_world(self, *, name=None, slug=None, system_id=None, visibility="private", owner_id=None):
        """Создать мир отдельной транзакцией: операции лобби требуют чистой сессии."""
        identifier = uuid4()

        async with self.sessions() as session:
            world = await world_service.create_world(
                session,
                name=name or f"World {identifier.hex[:8]}",
                slug=slug or f"world-{identifier.hex}",
                description=None,
                system_id=system_id,
                visibility_scope=visibility,
                owner_id=self.owner_id if owner_id is None else owner_id,
            )
            await session.commit()
            return world

    async def _create_game(self, *, system_id, world_id=None, campaign_format="campaign"):
        async with self.sessions() as session:
            game = await lobby_service.create_game(
                session,
                self.owner_id,
                GameCreate(
                    system_id=system_id,
                    title="Game",
                    world_id=world_id,
                    campaign_format=campaign_format,
                ),
            )
            await session.commit()
            return game

    async def _world_row(self, world_id):
        async with self.sessions() as session:
            return (
                await session.execute(select(_WORLDS).where(_WORLDS.c.id == world_id))
            ).mappings().one()

    async def _game_row(self, game_id):
        async with self.sessions() as session:
            return (
                await session.execute(select(_GAMES).where(_GAMES.c.id == game_id))
            ).mappings().one()

    # --- Совместимость и закрепление мира за игрой -------------------------

    async def test_unassigned_world_can_be_used_by_any_system(self):
        world = await self._create_world()

        first = await self._create_game(system_id=self.system_a, world_id=world.id)
        second = await self._create_game(system_id=self.system_b, world_id=world.id)

        self.assertEqual((await self._game_row(first.id))["world_id"], world.id)
        self.assertEqual((await self._game_row(second.id))["world_id"], world.id)

    async def test_world_of_other_system_is_rejected(self):
        world = await self._create_world(system_id=self.system_a)

        async with self.sessions() as session:
            with self.assertRaises(game_errors.GameStateConflict):
                await lobby_service.create_game(
                    session,
                    self.owner_id,
                    GameCreate(system_id=self.system_b, title="Game", world_id=world.id),
                )
            await session.rollback()

        # Та же игра с собственной системой мира создаётся без отказа.
        game = await self._create_game(system_id=self.system_a, world_id=world.id)
        self.assertEqual((await self._game_row(game.id))["world_id"], world.id)

    async def test_several_games_share_one_world(self):
        world = await self._create_world(system_id=self.system_a)
        first = await self._create_game(system_id=self.system_a, world_id=world.id)
        second = await self._create_game(system_id=self.system_a, world_id=world.id)

        self.assertNotEqual(first.id, second.id)
        self.assertEqual((await self._game_row(first.id))["world_id"], (await self._game_row(second.id))["world_id"])

    async def test_one_shot_may_have_no_world(self):
        game = await self._create_game(system_id=self.system_a, campaign_format="one_shot")
        row = await self._game_row(game.id)

        self.assertIsNone(row["world_id"])
        self.assertEqual(row["campaign_format"], "one_shot")

    async def test_world_can_be_attached_and_detached_from_game(self):
        world = await self._create_world(system_id=self.system_a)
        game = await self._create_game(system_id=self.system_a, campaign_format="one_shot")

        async with self.sessions() as session:
            updated = await lobby_service.update_game(
                session, game.id, self.owner_id, GameUpdate(world_id=world.id)
            )
            await session.commit()
            self.assertEqual(updated.world_id, world.id)

        async with self.sessions() as session:
            updated = await lobby_service.update_game(
                session, game.id, self.owner_id, GameUpdate(world_id=None)
            )
            await session.commit()
            self.assertIsNone(updated.world_id)

        self.assertIsNone((await self._game_row(game.id))["world_id"])

    async def test_unknown_or_archived_world_cannot_be_attached(self):
        world = await self._create_world(system_id=self.system_a)
        game = await self._create_game(system_id=self.system_a)

        async with self.sessions() as session:
            with self.assertRaises(game_errors.GameNotFound):
                await lobby_service.create_game(
                    session,
                    self.owner_id,
                    GameCreate(system_id=self.system_a, title="Game", world_id=uuid4()),
                )
            await session.rollback()

        async with self.sessions() as session:
            await world_service.deactivate_world(session, world.id, can_manage=True)
            await session.commit()

        # Архивный мир нельзя подключить к новой игре...
        async with self.sessions() as session:
            with self.assertRaises(game_errors.GameNotFound):
                await lobby_service.create_game(
                    session,
                    self.owner_id,
                    GameCreate(system_id=self.system_a, title="Game", world_id=world.id),
                )
            await session.rollback()

        # ...и нельзя закрепить на существующей игре.
        async with self.sessions() as session:
            with self.assertRaises(game_errors.GameNotFound):
                await lobby_service.update_game(
                    session, game.id, self.owner_id, GameUpdate(world_id=world.id)
                )
            await session.rollback()

        self.assertIsNone((await self._game_row(game.id))["world_id"])

    # --- Защита привязки мира ----------------------------------------------

    async def test_binding_of_used_world_cannot_be_changed(self):
        world = await self._create_world(system_id=self.system_a)
        await self._create_game(system_id=self.system_a, world_id=world.id)

        async with self.sessions() as session:
            with self.assertRaises(world_errors.WorldConflict):
                await world_service.update_world(
                    session, world.id, can_manage=True, system_id=self.system_b
                )
            await session.rollback()

        async with self.sessions() as session:
            with self.assertRaises(world_errors.WorldConflict):
                await world_service.update_world(
                    session, world.id, can_manage=True, clear_system=True
                )
            await session.rollback()

        self.assertEqual((await self._world_row(world.id))["system_id"], self.system_a)

    async def test_binding_of_unused_world_can_be_changed_and_cleared(self):
        world = await self._create_world(system_id=self.system_a)

        async with self.sessions() as session:
            moved = await world_service.update_world(
                session, world.id, can_manage=True, system_id=self.system_b
            )
            await session.commit()
            self.assertEqual(moved.system_id, self.system_b)

        async with self.sessions() as session:
            cleared = await world_service.update_world(
                session, world.id, can_manage=True, clear_system=True
            )
            await session.commit()
            self.assertIsNone(cleared.system_id)

    async def test_world_requires_existing_system(self):
        async with self.sessions() as session:
            with self.assertRaises(world_errors.WorldConflict):
                await world_service.create_world(
                    session,
                    name="Orphan",
                    slug="orphan-world",
                    description=None,
                    system_id=uuid4(),
                    visibility_scope="private",
                    owner_id=self.owner_id,
                )
            await session.rollback()

    async def test_duplicate_name_or_slug_is_rejected(self):
        world = await self._create_world(name="Aldmor", slug="aldmor")

        async with self.sessions() as session:
            with self.assertRaises(world_errors.WorldConflict):
                await world_service.create_world(
                    session,
                    name="Aldmor",
                    slug="aldmor-two",
                    description=None,
                    system_id=None,
                    visibility_scope="private",
                    owner_id=self.owner_id,
                )
            await session.rollback()

        other = await self._create_world(name="Bregmar", slug="bregmar")

        async with self.sessions() as session:
            with self.assertRaises(world_errors.WorldConflict):
                await world_service.update_world(
                    session, world.id, can_manage=True, name="Bregmar"
                )
            await session.rollback()

        # Свободный код принимается: конфликтуют только занятые имя и код.
        async with self.sessions() as session:
            renamed = await world_service.update_world(
                session, world.id, can_manage=True, slug="aldmor-renamed"
            )
            await session.commit()
            self.assertEqual(renamed.slug, "aldmor-renamed")

        self.assertEqual((await self._world_row(other.id))["slug"], "bregmar")

    # --- Каталог и видимость ------------------------------------------------

    async def test_catalog_filters(self):
        first = await self._create_world(name="Alpha", slug="alpha", system_id=self.system_a)
        second = await self._create_world(name="Beta", slug="beta", system_id=self.system_b)
        free = await self._create_world(name="Free Realm", slug="free-realm")

        async with self.sessions() as session:
            by_system = await world_service.list_worlds(
                session, viewer_id=self.owner_id, system_id=self.system_a
            )
            unassigned = await world_service.list_worlds(
                session, viewer_id=self.owner_id, only_unassigned=True
            )
            found = await world_service.list_worlds(
                session, viewer_id=self.owner_id, search="beta"
            )

        self.assertEqual([world.id for world in by_system], [first.id])
        self.assertEqual([world.id for world in unassigned], [free.id])
        self.assertEqual([world.id for world in found], [second.id])

        # Фильтр ничего не применяет: привязки остаются как были.
        self.assertEqual((await self._world_row(first.id))["system_id"], self.system_a)
        self.assertIsNone((await self._world_row(free.id))["system_id"])

    async def test_visibility_of_private_and_public_worlds(self):
        private = await self._create_world(name="Private Realm", slug="private-realm")
        public = await self._create_world(
            name="Open Realm", slug="open-realm", visibility="public"
        )

        async with self.sessions() as session:
            await world_service.get_world(session, private.id, viewer_id=self.owner_id)
            await world_service.get_world(session, public.id, viewer_id=None)

            with self.assertRaises(world_errors.WorldNotFound):
                await world_service.get_world(session, private.id, viewer_id=self.stranger_id)

            with self.assertRaises(world_errors.WorldNotFound):
                await world_service.get_world(session, private.id, viewer_id=None)

            # Право раздела «контент» видит закрытый мир.
            await world_service.get_world(
                session, private.id, viewer_id=self.stranger_id, can_manage=True
            )

            listed = [
                world.id
                for world in await world_service.list_worlds(session, viewer_id=self.stranger_id)
            ]
            self.assertEqual(listed, [public.id])

            managed = [
                world.id
                for world in await world_service.list_worlds(
                    session, viewer_id=self.stranger_id, can_manage=True
                )
            ]
            self.assertEqual(sorted(managed), sorted([private.id, public.id]))

    async def test_limited_scope_is_not_shared(self):
        """Область limited читается как private, пока нет делегированных ролей мира (ОП-19)."""
        world = await self._create_world(
            name="Limited Realm", slug="limited-realm", visibility="limited"
        )

        async with self.sessions() as session:
            with self.assertRaises(world_errors.WorldNotFound):
                await world_service.get_world(session, world.id, viewer_id=self.stranger_id)

            listed = [
                world.id
                for world in await world_service.list_worlds(session, viewer_id=self.stranger_id)
            ]
            self.assertEqual(listed, [])

    async def test_only_owner_may_change_world(self):
        world = await self._create_world()

        async with self.sessions() as session:
            with self.assertRaises(world_errors.WorldNotFound):
                await world_service.update_world(
                    session, world.id, viewer_id=self.stranger_id, name="Renamed"
                )
            await session.rollback()

        async with self.sessions() as session:
            renamed = await world_service.update_world(
                session, world.id, viewer_id=self.owner_id, name="Renamed"
            )
            await session.commit()
            self.assertEqual(renamed.name, "Renamed")

    async def test_archived_world_is_hidden_but_keeps_games(self):
        world = await self._create_world(system_id=self.system_a)
        game = await self._create_game(system_id=self.system_a, world_id=world.id)

        async with self.sessions() as session:
            archived = await world_service.deactivate_world(
                session, world.id, viewer_id=self.owner_id
            )
            await session.commit()
            self.assertFalse(archived.is_active)

        async with self.sessions() as session:
            listed = [
                world.id
                for world in await world_service.list_worlds(session, viewer_id=self.owner_id)
            ]
            self.assertEqual(listed, [])

            with self.assertRaises(world_errors.WorldNotFound):
                await world_service.assert_selectable(session, world.id)

        row = await self._game_row(game.id)
        self.assertEqual(row["world_id"], world.id)

        # Архивный мир по-прежнему читается владельцу, чтобы карточка игры не «осиротела».
        async with self.sessions() as session:
            still_there = await world_service.get_world(
                session, world.id, viewer_id=self.owner_id, active_only=False
            )
            self.assertFalse(still_there.is_active)

    # --- Удаление системы с закрепленным миром -----------------------------

    async def test_system_with_world_cannot_be_deleted(self):
        world = await self._create_world(system_id=self.system_b)

        async with self.sessions() as session:
            with self.assertRaises(GameSystemDeletionBlocked) as caught:
                await delete_game_system(session, self.system_b)
            await session.rollback()

        self.assertTrue(
            any("worlds" in blocker for blocker in caught.exception.blockers),
            f"в блокерах должен быть мир: {caught.exception.blockers}",
        )
        self.assertIsNotNone((await self._world_row(world.id))["system_id"])
