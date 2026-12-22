# tests/python/games/test_npc_behaviour.py

"""Поведение НПС в игре (ТЗ §6.4, ПР-18).

Проверяет собственное восприятие НПС (радиус и преграды, без чужого зрения),
утрату цели с сохранением памяти, переключение режимов без сброса, профили
поведения, права мастера и защиту схемы.
"""

from __future__ import annotations
import os
import unittest
from uuid import uuid4

from pydantic import ValidationError
from sqlalchemy import insert, select, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.engine import make_url
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.pool import NullPool

from backend.app.infrastructure.database.model_registry import configure_models
from backend.app.modules.catalog.models.worldbuilding import NPC
from backend.app.modules.game_systems.models.game_systems import GameSystem
from backend.app.modules.games.errors import (
    GameAccessDenied,
    GameNotFound,
    GameStateConflict,
    InvalidGameInput,
)
from backend.app.modules.games.models.lobby import Game, Session
from backend.app.modules.games.models.npc_behaviour import GameNpcBehaviour
from backend.app.modules.games.models.npc_knowledge import GameNpcKnowledge
from backend.app.modules.games.schemas.npc_behaviour import (
    NpcBehaviourCreate,
    NpcBehaviourUpdate,
    NpcKnowledgeCreate,
    NpcStepRead,
    RoutePoint,
)
from backend.app.modules.games.services.npc_behaviour_service import (
    MAX_STEP_MESSAGES,
    add_knowledge,
    create_behaviour,
    delete_behaviour,
    delete_knowledge,
    get_behaviour,
    list_behaviours,
    list_knowledge,
    read_perception,
    step_automatic,
    step_automatic_for_session,
    step_behaviour,
    update_behaviour,
)
from backend.app.modules.maps.map_scene_models import GameScene, SceneToken
from backend.app.modules.maps.models import CampaignMap, MapHex, MapLayer
from backend.app.modules.maps.geometry.hex_geometry import offset_to_axial_oddr
from tests.python.rules.pg_support import (
    PostgresTestCase,
    apply_migrations,
    require_connection,
)


configure_models()

_GAME_SYSTEMS = GameSystem.__table__
_GAMES = Game.__table__
_SESSIONS = Session.__table__
_NPCS = NPC.__table__
_MAPS = CampaignMap.__table__
_LAYERS = MapLayer.__table__
_HEXES = MapHex.__table__
_SCENES = GameScene.__table__
_TOKENS = SceneToken.__table__
_BEHAVIOURS = GameNpcBehaviour.__table__
_KNOWLEDGE = GameNpcKnowledge.__table__

_GRID_ROWS = 5
_GRID_COLS = 5
_VISIBILITY = {
    "visibility": {
        "line_of_sight": True,
        "use_elevation": True,
        "blocker_key": "cover",
    }
}


class NpcBehaviourSchemaTests(unittest.TestCase):
    """Контракты без базы: маршрут, режимы и радиус."""

    def test_create_rejects_duplicate_route_points(self):
        with self.assertRaises(ValidationError):
            NpcBehaviourCreate(
                route=[RoutePoint(grid_x=1, grid_y=1), RoutePoint(grid_x=1, grid_y=1)],
            )

    def test_create_rejects_radius_above_limit(self):
        with self.assertRaises(ValidationError):
            NpcBehaviourCreate(perception_radius=61)

    def test_create_rejects_hearing_above_limit(self):
        with self.assertRaises(ValidationError):
            NpcBehaviourCreate(hearing_radius=61)

    def test_knowledge_position_requires_token(self):
        with self.assertRaises(ValidationError):
            NpcKnowledgeCreate(kind="target_position")

    def test_knowledge_note_requires_text(self):
        with self.assertRaises(ValidationError):
            NpcKnowledgeCreate(kind="note", text="   ")

    def test_knowledge_note_rejects_token(self):
        with self.assertRaises(ValidationError):
            NpcKnowledgeCreate(kind="note", text="Заметка", target_token_id=uuid4())

    def test_update_rejects_null_mode(self):
        with self.assertRaises(ValidationError):
            NpcBehaviourUpdate(mode=None)

    def test_update_rejects_target_and_clear_together(self):
        with self.assertRaises(ValidationError):
            NpcBehaviourUpdate(target_token_id=uuid4(), clear_target=True)


class NpcBehaviourTests(PostgresTestCase):
    """Поведение НПС на PostgreSQL."""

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

        self.schema = f"wl_npc_beh_{uuid4().hex}"
        self.master_id = uuid4()
        self.player_id = uuid4()
        self.stranger_id = uuid4()
        self.system_id = uuid4()
        self.game_id = uuid4()
        self.map_id = uuid4()
        self.layer_id = uuid4()
        self.scene_id = uuid4()
        self.npc_id = uuid4()
        self.enemy_npc_id = uuid4()
        self.lone_npc_id = uuid4()
        self.npc_token_id = uuid4()
        self.enemy_token_id = uuid4()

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
            await self._user(connection, self.master_id)
            await self._user(connection, self.player_id)
            await self._user(connection, self.stranger_id)
            await connection.execute(
                insert(_GAME_SYSTEMS).values(
                    id=self.system_id,
                    name=f"Система {uuid4().hex[:8]}",
                    slug=f"sys-{uuid4().hex[:8]}",
                    rules_engine_version="1.0",
                    is_active=True,
                )
            )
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
            await self._npc(connection, self.npc_id, "Стражник")
            await self._npc(connection, self.enemy_npc_id, "Гоблин")
            await self._npc(connection, self.lone_npc_id, "Беглец")
            await connection.execute(
                insert(_MAPS).values(
                    id=self.map_id,
                    game_id=self.game_id,
                    title="Поле",
                    map_type="hex",
                    grid_settings_json=_VISIBILITY,
                    fog_of_war_enabled=True,
                )
            )
            await connection.execute(
                insert(_LAYERS).values(
                    id=self.layer_id,
                    map_id=self.map_id,
                    name="Сетка",
                    layer_type="vector_tiles",
                    z_index=1,
                )
            )
            await self._grid(connection)
            await connection.execute(
                insert(_SCENES).values(
                    id=self.scene_id,
                    game_id=self.game_id,
                    map_id=self.map_id,
                    title="Лагерь",
                    is_active=True,
                )
            )
            await self._token(connection, self.npc_token_id, self.npc_id, 0, 0)
            await self._token(connection, self.enemy_token_id, self.enemy_npc_id, 2, 0)

    async def _user(self, connection, user_id) -> None:
        await connection.execute(
            text(
                "INSERT INTO users (id, email_encrypted, email_hash, nickname, "
                "is_email_verified, is_active, is_2fa_enabled) "
                "VALUES (:id, :email, :email_hash, :nickname, false, true, false)"
            ),
            {
                "id": str(user_id),
                "email": f"encrypted-{uuid4().hex}",
                "email_hash": uuid4().hex,
                "nickname": f"user-{uuid4().hex[:12]}",
            },
        )

    async def _npc(self, connection, npc_id, name: str) -> None:
        await connection.execute(
            insert(_NPCS).values(
                id=npc_id,
                system_id=self.system_id,
                name=name,
                armor_class=12,
                hit_points=10,
                visibility_scope="private",
                is_active=True,
            )
        )

    async def _grid(self, connection) -> None:
        rows = []

        for row in range(_GRID_ROWS):
            for col in range(_GRID_COLS):
                q, r = offset_to_axial_oddr(col, row)
                rows.append({
                    "id": uuid4(),
                    "layer_id": self.layer_id,
                    "axial_q": q,
                    "axial_r": r,
                    "h3_index": f"{row}:{col}",
                    "is_visible_to_players": False,
                    "explored_by_players": False,
                    "data_json": {},
                })

        await connection.execute(insert(_HEXES), rows)

    async def _token(self, connection, token_id, npc_id, grid_x: int, grid_y: int) -> None:
        await connection.execute(
            insert(_TOKENS).values(
                id=token_id,
                scene_id=self.scene_id,
                npc_id=npc_id,
                owner_id=self.master_id,
                image_url="/static/images/default-avatar.jpg",
                display_name=f"Токен {grid_x}:{grid_y}",
                grid_x=grid_x,
                grid_y=grid_y,
                hp_current=10,
                hp_max=10,
            )
        )

    async def _block(self, col: int, row: int) -> None:
        q, r = offset_to_axial_oddr(col, row)

        async with self.engine.begin() as connection:
            await connection.execute(
                _HEXES.update()
                .where(_HEXES.c.layer_id == self.layer_id, _HEXES.c.axial_q == q, _HEXES.c.axial_r == r)
                .values(data_json={"cover": True})
            )

    async def _move(self, token_id, grid_x: int, grid_y: int) -> None:
        async with self.engine.begin() as connection:
            await connection.execute(
                _TOKENS.update().where(_TOKENS.c.id == token_id).values(grid_x=grid_x, grid_y=grid_y)
            )

    async def cleanup_database(self):
        if self.engine is not None:
            await self.engine.dispose()

        try:
            async with self.admin_engine.begin() as connection:
                await connection.execute(text(f'DROP SCHEMA IF EXISTS "{self.schema}" CASCADE'))
        finally:
            await self.admin_engine.dispose()

    def _payload(self, **overrides) -> NpcBehaviourCreate:
        data = {
            "scene_id": self.scene_id,
            "mode": "automatic",
            "profile": "guard",
            "perception_radius": 3,
        }
        data.update(overrides)
        return NpcBehaviourCreate(**data)

    async def _create(self, **overrides) -> GameNpcBehaviour:
        async with self.sessions() as session:
            behaviour = await create_behaviour(
                session, self.game_id, self.npc_id, self.master_id, self._payload(**overrides),
            )
            await session.commit()
            return behaviour

    async def _create_manual(self) -> GameNpcBehaviour:
        async with self.sessions() as session:
            behaviour = await create_behaviour(
                session, self.game_id, self.enemy_npc_id, self.master_id,
                NpcBehaviourCreate(scene_id=self.scene_id, mode="manual", profile="idle"),
            )
            await session.commit()
            return behaviour

    # ------------------------------------------------------------------ #
    #  Права и настройка
    # ------------------------------------------------------------------ #

    async def test_create_requires_master(self):
        async with self.sessions() as session:
            with self.assertRaises(GameAccessDenied):
                await create_behaviour(
                    session, self.game_id, self.npc_id, self.player_id, self._payload(),
                )

    async def test_create_requires_placed_npc(self):
        async with self.sessions() as session:
            with self.assertRaises(InvalidGameInput):
                await create_behaviour(
                    session, self.game_id, self.lone_npc_id, self.master_id,
                    self._payload(),
                )

    async def test_create_discovers_scene_with_npc(self):
        behaviour = await self._create(scene_id=None)
        self.assertEqual(behaviour.scene_id, self.scene_id)
        self.assertEqual(behaviour.status, "active")

    async def test_create_rejects_second_behaviour(self):
        await self._create()

        async with self.sessions() as session:
            with self.assertRaises(GameStateConflict):
                await create_behaviour(
                    session, self.game_id, self.npc_id, self.master_id, self._payload(),
                )

    async def test_create_rejects_foreign_scene(self):
        async with self.sessions() as session:
            with self.assertRaises(InvalidGameInput):
                await create_behaviour(
                    session, self.game_id, self.npc_id, self.master_id,
                    self._payload(scene_id=uuid4()),
                )

    async def test_get_requires_master_and_existing(self):
        async with self.sessions() as session:
            with self.assertRaises(GameAccessDenied):
                await get_behaviour(session, self.game_id, self.npc_id, self.player_id)

            with self.assertRaises(GameNotFound):
                await get_behaviour(session, self.game_id, self.npc_id, self.master_id)

    async def test_list_returns_only_game_behaviours(self):
        await self._create()

        async with self.sessions() as session:
            items = await list_behaviours(session, self.game_id, self.master_id)
            self.assertEqual([item.npc_id for item in items], [self.npc_id])

    async def test_delete_then_missing(self):
        await self._create()

        async with self.sessions() as session:
            await delete_behaviour(session, self.game_id, self.npc_id, self.master_id)
            await session.commit()

        async with self.sessions() as session:
            with self.assertRaises(GameNotFound):
                await get_behaviour(session, self.game_id, self.npc_id, self.master_id)

    # ------------------------------------------------------------------ #
    #  Собственное восприятие
    # ------------------------------------------------------------------ #

    async def test_perception_limited_by_own_radius(self):
        await self._create(perception_radius=3)
        await self._move(self.enemy_token_id, 4, 4)

        async with self.sessions() as session:
            perception = await read_perception(session, self.game_id, self.npc_id, self.master_id)

        self.assertTrue(perception.available)
        self.assertEqual(perception.tokens, [])

    async def test_perception_sees_target_in_radius(self):
        await self._create(perception_radius=3)

        async with self.sessions() as session:
            perception = await read_perception(session, self.game_id, self.npc_id, self.master_id)

        self.assertTrue(perception.available)
        self.assertEqual([item.token_id for item in perception.tokens], [self.enemy_token_id])
        self.assertEqual(perception.tokens[0].distance, 2)

    async def test_perception_blocked_by_cover(self):
        await self._create(perception_radius=3)
        await self._block(1, 0)

        async with self.sessions() as session:
            perception = await read_perception(session, self.game_id, self.npc_id, self.master_id)

        self.assertTrue(perception.available)
        self.assertEqual(perception.tokens, [])

    async def test_perception_does_not_borrow_other_vision(self):
        """Второй НПС с большим радиусом не расширяет зрение первого."""
        scout_id = uuid4()
        scout_npc_id = uuid4()
        scout_token_id = uuid4()

        async with self.engine.begin() as connection:
            await self._npc(connection, scout_npc_id, "Разведчик")
            await self._token(connection, scout_token_id, scout_npc_id, 4, 4)

        await self._create(perception_radius=1)
        await self._move(self.enemy_token_id, 3, 0)

        async with self.sessions() as session:
            perception = await read_perception(session, self.game_id, self.npc_id, self.master_id)

        self.assertEqual(perception.tokens, [])

    async def test_perception_requires_master(self):
        await self._create()

        async with self.sessions() as session:
            with self.assertRaises(GameAccessDenied):
                await read_perception(session, self.game_id, self.npc_id, self.player_id)

    async def test_perception_reports_unplaced_npc(self):
        async with self.engine.begin() as connection:
            await connection.execute(
                _TOKENS.delete().where(_TOKENS.c.id == self.npc_token_id)
            )

        await self._create(scene_id=None)

        async with self.sessions() as session:
            behaviour = await get_behaviour(session, self.game_id, self.npc_id, self.master_id)
            perception = await read_perception(session, self.game_id, self.npc_id, self.master_id)

        self.assertIsNone(behaviour.scene_id)
        self.assertFalse(perception.available)
        self.assertEqual(perception.reason, "not_placed")

        async with self.sessions() as session:
            result = await step_behaviour(session, self.game_id, self.npc_id, self.master_id)
            await session.commit()

        self.assertEqual(result["status"], "waiting_master")
        self.assertEqual(result["decision"]["reason"], "not_placed")

    # ------------------------------------------------------------------ #
    #  Профили, утрата цели, переключение режимов
    # ------------------------------------------------------------------ #

    async def test_manual_mode_waits_for_master(self):
        await self._create(mode="manual")

        async with self.sessions() as session:
            result = await step_behaviour(session, self.game_id, self.npc_id, self.master_id)
            await session.commit()

        self.assertEqual(result["status"], "waiting_master")
        self.assertEqual(result["decision"]["action"], "wait_master")
        self.assertEqual(result["decision"]["reason"], "manual_mode")

    async def test_guard_alerts_on_intruder(self):
        await self._create(profile="guard", perception_radius=3)

        async with self.sessions() as session:
            result = await step_behaviour(session, self.game_id, self.npc_id, self.master_id)
            await session.commit()

        self.assertEqual(result["status"], "active")
        self.assertEqual(result["decision"]["action"], "alert")
        self.assertEqual(result["decision"]["target_token_id"], str(self.enemy_token_id))
        self.assertEqual(NpcStepRead.model_validate(result).perception.available, True)

    async def test_guard_holds_without_intruders(self):
        await self._create(profile="guard", perception_radius=1)
        await self._move(self.enemy_token_id, 4, 4)

        async with self.sessions() as session:
            result = await step_behaviour(session, self.game_id, self.npc_id, self.master_id)
            await session.commit()

        self.assertEqual(result["decision"]["action"], "hold_position")

    async def test_patrol_returns_next_route_point(self):
        await self._create(profile="patrol", route=[RoutePoint(grid_x=0, grid_y=0), RoutePoint(grid_x=3, grid_y=3)])
        await self._move(self.enemy_token_id, 4, 4)

        async with self.sessions() as session:
            result = await step_behaviour(session, self.game_id, self.npc_id, self.master_id)
            await session.commit()

        self.assertEqual(result["decision"]["action"], "patrol_next")
        self.assertEqual(result["decision"]["grid_x"], 3)
        self.assertEqual(result["decision"]["grid_y"], 3)

    async def test_patrol_without_route_falls_back_to_idle(self):
        await self._create(profile="patrol", route=[])
        await self._move(self.enemy_token_id, 4, 4)

        async with self.sessions() as session:
            result = await step_behaviour(session, self.game_id, self.npc_id, self.master_id)
            await session.commit()

        self.assertEqual(result["decision"]["action"], "idle")
        self.assertEqual(result["decision"]["reason"], "fallback_no_route")

    async def test_follow_remembers_target_position(self):
        await self._create(profile="follow", perception_radius=3, target_token_id=self.enemy_token_id)

        async with self.sessions() as session:
            result = await step_behaviour(session, self.game_id, self.npc_id, self.master_id)
            await session.commit()

        self.assertEqual(result["decision"]["action"], "follow")

        async with self.sessions() as session:
            behaviour = await get_behaviour(session, self.game_id, self.npc_id, self.master_id)

        self.assertIsNotNone(behaviour.last_known_json)
        self.assertEqual(behaviour.last_known_json["grid_x"], 2)
        self.assertEqual(behaviour.last_known_json["grid_y"], 0)

    async def test_lost_target_keeps_memory_and_searches(self):
        await self._create(profile="follow", perception_radius=3, target_token_id=self.enemy_token_id)

        async with self.sessions() as session:
            await step_behaviour(session, self.game_id, self.npc_id, self.master_id)
            await session.commit()

        await self._move(self.enemy_token_id, 4, 4)

        async with self.sessions() as session:
            result = await step_behaviour(session, self.game_id, self.npc_id, self.master_id)
            await session.commit()

        self.assertEqual(result["status"], "target_lost")
        self.assertEqual(result["decision"]["action"], "search_last_known")

        async with self.sessions() as session:
            behaviour = await get_behaviour(session, self.game_id, self.npc_id, self.master_id)

        self.assertEqual(behaviour.status, "target_lost")
        self.assertEqual(behaviour.last_known_json["grid_x"], 2)

    async def test_lost_target_without_memory_waits_master(self):
        await self._create(profile="follow", perception_radius=1, target_token_id=self.enemy_token_id)
        await self._move(self.enemy_token_id, 4, 4)

        async with self.sessions() as session:
            result = await step_behaviour(session, self.game_id, self.npc_id, self.master_id)
            await session.commit()

        self.assertEqual(result["status"], "target_lost")
        self.assertEqual(result["decision"]["action"], "wait_master")

    async def test_switching_mode_keeps_route_and_target(self):
        await self._create(
            mode="manual",
            profile="patrol",
            route=[RoutePoint(grid_x=1, grid_y=1)],
            target_token_id=self.enemy_token_id,
        )

        async with self.sessions() as session:
            await update_behaviour(
                session, self.game_id, self.npc_id, self.master_id,
                NpcBehaviourUpdate(mode="automatic"),
            )
            await session.commit()

        async with self.sessions() as session:
            behaviour = await get_behaviour(session, self.game_id, self.npc_id, self.master_id)

        self.assertEqual(behaviour.mode, "automatic")
        self.assertEqual(behaviour.profile, "patrol")
        self.assertEqual(behaviour.route_json, [{"grid_x": 1, "grid_y": 1}])
        self.assertEqual(behaviour.target_token_id, self.enemy_token_id)

    async def test_update_clear_target(self):
        await self._create(target_token_id=self.enemy_token_id)

        async with self.sessions() as session:
            behaviour = await update_behaviour(
                session, self.game_id, self.npc_id, self.master_id,
                NpcBehaviourUpdate(clear_target=True),
            )
            await session.commit()

        self.assertIsNone(behaviour.target_token_id)

    async def test_update_rejects_foreign_target(self):
        await self._create()

        async with self.sessions() as session:
            with self.assertRaises(InvalidGameInput):
                await update_behaviour(
                    session, self.game_id, self.npc_id, self.master_id,
                    NpcBehaviourUpdate(target_token_id=uuid4()),
                )

    # ------------------------------------------------------------------ #
    #  Защита схемы
    # ------------------------------------------------------------------ #

    async def test_database_rejects_unknown_status(self):
        async with self.engine.begin() as connection:
            with self.assertRaises(IntegrityError):
                await connection.execute(
                    insert(_BEHAVIOURS).values(
                        id=uuid4(),
                        game_id=self.game_id,
                        npc_id=self.npc_id,
                        status="flying",
                    )
                )

    async def test_database_rejects_duplicate_npc(self):
        async with self.engine.begin() as connection:
            await connection.execute(
                insert(_BEHAVIOURS).values(id=uuid4(), game_id=self.game_id, npc_id=self.npc_id)
            )

        with self.assertRaises(IntegrityError):
            async with self.engine.begin() as connection:
                await connection.execute(
                    insert(_BEHAVIOURS).values(id=uuid4(), game_id=self.game_id, npc_id=self.npc_id)
                )

    async def test_database_rejects_radius_above_limit(self):
        async with self.engine.begin() as connection:
            with self.assertRaises(IntegrityError):
                await connection.execute(
                    insert(_BEHAVIOURS).values(
                        id=uuid4(),
                        game_id=self.game_id,
                        npc_id=self.npc_id,
                        perception_radius=61,
                    )
                )

    # ------------------------------------------------------------------ #
    #  Слух (ТЗ §6.4)
    # ------------------------------------------------------------------ #

    async def test_hearing_sense_through_cover(self):
        await self._create(perception_radius=3, hearing_radius=4)
        await self._block(1, 0)

        async with self.sessions() as session:
            perception = await read_perception(session, self.game_id, self.npc_id, self.master_id)

        self.assertTrue(perception.available)
        self.assertEqual(perception.hearing_radius, 4)
        self.assertEqual([item.sense for item in perception.tokens], ["hearing"])
        self.assertEqual(perception.tokens[0].distance, 2)

    async def test_sight_has_priority_over_hearing(self):
        await self._create(perception_radius=3, hearing_radius=4)

        async with self.sessions() as session:
            perception = await read_perception(session, self.game_id, self.npc_id, self.master_id)

        self.assertEqual([item.sense for item in perception.tokens], ["sight"])

    async def test_hearing_without_radius_is_silent(self):
        await self._create(perception_radius=3, hearing_radius=0)
        await self._block(1, 0)

        async with self.sessions() as session:
            perception = await read_perception(session, self.game_id, self.npc_id, self.master_id)

        self.assertEqual(perception.tokens, [])
        self.assertEqual(perception.hearing_radius, 0)

    async def test_guard_alerts_on_heard_intruder(self):
        await self._create(perception_radius=3, hearing_radius=4)
        await self._block(1, 0)

        async with self.sessions() as session:
            result = await step_behaviour(session, self.game_id, self.npc_id, self.master_id)

        self.assertEqual(result["decision"]["reason"], "intruder_heard")
        self.assertEqual(result["decision"]["sense"], "hearing")

    # ------------------------------------------------------------------ #
    #  Знания от мастера (ТЗ §6.4)
    # ------------------------------------------------------------------ #

    async def test_master_position_knowledge_becomes_memory(self):
        await self._create(perception_radius=1)

        async with self.sessions() as session:
            knowledge = await add_knowledge(
                session, self.game_id, self.npc_id, self.master_id,
                NpcKnowledgeCreate(kind="target_position", target_token_id=self.enemy_token_id),
            )
            await session.commit()

        self.assertEqual(knowledge.kind, "target_position")
        self.assertEqual(knowledge.source, "master")
        self.assertEqual(knowledge.payload_json["grid_x"], 2)

        async with self.sessions() as session:
            behaviour = await get_behaviour(session, self.game_id, self.npc_id, self.master_id)

        self.assertEqual(behaviour.last_known_json["source"], "master")
        self.assertEqual(behaviour.last_known_json["grid_x"], 2)
        self.assertIsNone(behaviour.target_token_id)

    async def test_master_note_is_listed_and_deleted(self):
        await self._create()

        async with self.sessions() as session:
            knowledge = await add_knowledge(
                session, self.game_id, self.npc_id, self.master_id,
                NpcKnowledgeCreate(kind="note", text="Слышал шаги у ворот"),
            )
            await session.commit()

        async with self.sessions() as session:
            items = await list_knowledge(session, self.game_id, self.npc_id, self.master_id)
            self.assertEqual([item.payload_json["text"] for item in items], ["Слышал шаги у ворот"])

            await delete_knowledge(session, self.game_id, self.npc_id, knowledge.id, self.master_id)
            await session.commit()

        async with self.sessions() as session:
            self.assertEqual(await list_knowledge(session, self.game_id, self.npc_id, self.master_id), [])

    async def test_knowledge_requires_master(self):
        await self._create()

        async with self.sessions() as session:
            with self.assertRaises(GameAccessDenied):
                await add_knowledge(
                    session, self.game_id, self.npc_id, self.player_id,
                    NpcKnowledgeCreate(kind="note", text="Подсказка"),
                )

            with self.assertRaises(GameAccessDenied):
                await list_knowledge(session, self.game_id, self.npc_id, self.player_id)

    async def test_knowledge_rejects_foreign_target(self):
        await self._create()

        async with self.sessions() as session:
            with self.assertRaises(InvalidGameInput):
                await add_knowledge(
                    session, self.game_id, self.npc_id, self.master_id,
                    NpcKnowledgeCreate(kind="target_position", target_token_id=uuid4()),
                )

    async def test_knowledge_requires_behaviour(self):
        async with self.sessions() as session:
            with self.assertRaises(GameNotFound):
                await add_knowledge(
                    session, self.game_id, self.npc_id, self.master_id,
                    NpcKnowledgeCreate(kind="note", text="Без настройки"),
                )

    # ------------------------------------------------------------------ #
    #  Сообщения мастера в шаге (ТЗ §6.4, ПР-18)
    # ------------------------------------------------------------------ #

    async def test_master_note_is_conveyed_in_step(self):
        await self._create()

        async with self.sessions() as session:
            await add_knowledge(
                session, self.game_id, self.npc_id, self.master_id,
                NpcKnowledgeCreate(kind="note", text="Слышал шаги у ворот"),
            )
            await session.commit()

        async with self.sessions() as session:
            result = await step_behaviour(session, self.game_id, self.npc_id, self.master_id)
            await session.commit()

        self.assertEqual(result["messages"], ["Слышал шаги у ворот"])

    async def test_master_position_knowledge_not_in_step_messages(self):
        await self._create()

        async with self.sessions() as session:
            await add_knowledge(
                session, self.game_id, self.npc_id, self.master_id,
                NpcKnowledgeCreate(kind="target_position", target_token_id=self.enemy_token_id),
            )
            await session.commit()

        async with self.sessions() as session:
            result = await step_behaviour(session, self.game_id, self.npc_id, self.master_id)
            await session.commit()

        # Позиция цели становится памятью, а не сообщением в шаге.
        self.assertEqual(result["messages"], [])

    async def test_step_messages_follow_note_limit(self):
        await self._create()

        async with self.sessions() as session:
            for index in range(MAX_STEP_MESSAGES + 5):
                await add_knowledge(
                    session, self.game_id, self.npc_id, self.master_id,
                    NpcKnowledgeCreate(kind="note", text=f"Заметка {index}"),
                )
            await session.commit()

        async with self.sessions() as session:
            result = await step_behaviour(session, self.game_id, self.npc_id, self.master_id)
            await session.commit()

        # В шаг попадают не все заметки, а не больше предела шага.
        self.assertEqual(len(result["messages"]), MAX_STEP_MESSAGES)

    async def test_step_does_not_move_token(self):
        # Шаг автоматики фиксирует решение, но не двигает фишку: перемещение
        # применяет мастер (ТЗ §6.4, ПР-18).
        await self._create(profile="patrol", route=[RoutePoint(grid_x=0, grid_y=0), RoutePoint(grid_x=3, grid_y=3)])
        await self._move(self.enemy_token_id, 4, 4)

        async with self.sessions() as session:
            result = await step_behaviour(session, self.game_id, self.npc_id, self.master_id)
            await session.commit()

        self.assertEqual(result["decision"]["action"], "patrol_next")
        self.assertEqual((result["decision"]["grid_x"], result["decision"]["grid_y"]), (3, 3))

        async with self.sessions() as session:
            token = (
                await session.execute(select(SceneToken).where(SceneToken.id == self.npc_token_id))
            ).scalar_one()

        # Фишка осталась на месте (0,0): автоматика её не двигает.
        self.assertEqual((token.grid_x, token.grid_y), (0, 0))

    # ------------------------------------------------------------------ #
    #  Автозапуск шага событием раунда
    # ------------------------------------------------------------------ #

    async def test_step_automatic_covers_only_automatic_npcs(self):
        await self._create(profile="guard")
        await self._create_manual()

        async with self.sessions() as session:
            steps = await step_automatic(session, self.game_id, self.master_id)
            await session.commit()

        self.assertEqual([step["status"] for step in steps], ["active"])
        self.assertEqual(steps[0]["decision"]["action"], "alert")

    async def test_step_automatic_includes_master_messages(self):
        await self._create()

        async with self.sessions() as session:
            await add_knowledge(
                session, self.game_id, self.npc_id, self.master_id,
                NpcKnowledgeCreate(kind="note", text="Держись под стеной"),
            )
            await session.commit()

        async with self.sessions() as session:
            steps = await step_automatic(session, self.game_id, self.master_id)
            await session.commit()

        self.assertEqual(len(steps), 1)
        self.assertEqual(steps[0]["messages"], ["Держись под стеной"])

    async def test_step_automatic_for_session_resolves_game(self):
        await self._create(profile="guard")
        session_id = uuid4()

        async with self.engine.begin() as connection:
            await connection.execute(
                insert(_SESSIONS).values(id=session_id, game_id=self.game_id, is_active=True)
            )

        async with self.sessions() as session:
            steps = await step_automatic_for_session(session, session_id, self.master_id)
            await session.commit()

        self.assertEqual(len(steps), 1)
        self.assertEqual(steps[0]["npc_id"], str(self.npc_id))

    async def test_step_automatic_for_missing_session(self):
        async with self.sessions() as session:
            with self.assertRaises(GameNotFound):
                await step_automatic_for_session(session, uuid4(), self.master_id)

    async def test_database_rejects_hearing_above_limit(self):
        async with self.engine.begin() as connection:
            with self.assertRaises(IntegrityError):
                await connection.execute(
                    insert(_BEHAVIOURS).values(
                        id=uuid4(),
                        game_id=self.game_id,
                        npc_id=self.npc_id,
                        hearing_radius=61,
                    )
                )
