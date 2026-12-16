# tests/python/maps/test_scene_clock.py

"""Шкала игрового времени сцены (ТЗ §6.4, ПР-17).

Время каждой сцены независимо, вне боя шкала двигается на длительность
действий, мастер может её корректировать. Во время боя продвижение по
длительности отклоняется: время идёт раундами.
"""

from __future__ import annotations
import os
import unittest
from uuid import uuid4

from sqlalchemy import insert, select, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.engine import make_url
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.pool import NullPool

from backend.app.infrastructure.database.model_registry import configure_models
from backend.app.modules.characters.models import CharacterSheet
from backend.app.modules.characters.schemas.effect_schemas import (
    EffectInstanceApplyIn,
    EffectModifierIn,
)
from backend.app.modules.characters.services import effect_service
from backend.app.modules.game_systems.models.game_systems import GameSystem
from backend.app.modules.games.models.lobby import Game, InitiativeTracker, Session as GameSession
from backend.app.modules.maps import errors
from backend.app.modules.maps.map_scene_models import GameScene, SceneClock
from backend.app.modules.maps.models import CampaignMap
from backend.app.modules.maps.scene_schemas import (
    SCENE_CLOCK_MAX_SECONDS,
    SceneClockAdvance,
    SceneClockSet,
    SceneCreate,
    SceneTokenCreate,
)
from backend.app.modules.maps.services import scene_clock_service as clock_service
from backend.app.modules.maps.services import scene_service as scenes
from tests.python.rules.pg_support import (
    PostgresTestCase,
    apply_migrations,
    require_connection,
)


configure_models()

_GAME_SYSTEMS = GameSystem.__table__
_GAMES = Game.__table__
_SESSIONS = GameSession.__table__
_MAPS = CampaignMap.__table__
_TRACKERS = InitiativeTracker.__table__
_SHEETS = CharacterSheet.__table__


class SceneClockTests(PostgresTestCase):
    """Шкала времени сцены на PostgreSQL."""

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

        self.schema = f"wl_clock_{uuid4().hex}"
        self.master_id = uuid4()
        self.other_id = uuid4()
        self.system_id = uuid4()
        self.game_id = uuid4()
        self.map_id = uuid4()
        self.session_id = uuid4()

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
            await self._user(connection, self.other_id)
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
            await connection.execute(
                insert(_SESSIONS).values(
                    id=self.session_id,
                    game_id=self.game_id,
                    title="Сессия времени",
                    is_active=True,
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

    async def cleanup_database(self):
        if self.engine is not None:
            await self.engine.dispose()

        try:
            async with self.admin_engine.begin() as connection:
                await connection.execute(text(f'DROP SCHEMA IF EXISTS "{self.schema}" CASCADE'))
        finally:
            await self.admin_engine.dispose()

    async def _scene(self, session_id=None):
        async with self.sessions() as session:
            scene = await scenes.create_scene(
                session, self.map_id, self.master_id,
                SceneCreate(title=f"Сцена {uuid4().hex[:6]}", session_id=session_id),
            )
            await session.commit()
            return scene.id

    async def _sheet(self, owner_id=None):
        """Игровой лист: на него ссылается токен сцены."""
        sheet_id = uuid4()
        async with self.sessions.begin() as session:
            await session.execute(
                _SHEETS.insert().values(
                    id=sheet_id,
                    player_id=owner_id or self.master_id,
                    game_id=self.game_id,
                    state_json=None,
                    revision=1,
                    is_active_in_game=True,
                )
            )

        return sheet_id

    async def _token(self, scene_id, sheet_id):
        """Токен сцены с игровым листом: лист считается присутствующим."""
        async with self.sessions() as session:
            await scenes.create_scene_token(
                session, scene_id, self.master_id,
                SceneTokenCreate(
                    character_sheet_id=sheet_id,
                    image_url="/media/token.png",
                    grid_x=0,
                    grid_y=0,
                ),
                self.map_id,
            )
            await session.commit()

    async def _effect(self, sheet_id, duration_value, duration_unit):
        async with self.sessions() as session:
            sheet = await session.get(CharacterSheet, sheet_id)
            await effect_service.apply_effect(
                session,
                sheet,
                EffectInstanceApplyIn(
                    source_type="spell",
                    modifiers=[EffectModifierIn(code="strength", value=2)],
                    duration_value=duration_value,
                    duration_unit=duration_unit,
                ),
            )
            await session.commit()

    async def _effects(self, sheet_id):
        async with self.sessions() as session:
            sheet = await session.get(CharacterSheet, sheet_id)
            read = await effect_service.read_effect_instances(session, sheet)

        return read.items

    # ------------------------------------------------------------------ #
    #  Чтение и продвижение
    # ------------------------------------------------------------------ #

    async def test_untouched_scene_reports_zero(self):
        scene_id = await self._scene()

        async with self.sessions() as session:
            clock = await clock_service.read_scene_clock(
                session, scene_id, self.master_id, self.map_id,
            )

        self.assertIsNone(clock)

    async def test_advance_creates_clock(self):
        scene_id = await self._scene()

        async with self.sessions() as session:
            clock = await clock_service.advance_scene_clock(
                session, scene_id, self.master_id,
                SceneClockAdvance(seconds=600, reason="долгий привал"),
                self.map_id,
            )
            await session.commit()

        self.assertEqual(clock.elapsed_seconds, 600)
        self.assertEqual(clock.last_reason, "долгий привал")

    async def test_advance_accumulates(self):
        scene_id = await self._scene()

        async with self.sessions() as session:
            await clock_service.advance_scene_clock(
                session, scene_id, self.master_id, SceneClockAdvance(seconds=60), self.map_id,
            )
            await session.commit()

        async with self.sessions() as session:
            clock = await clock_service.advance_scene_clock(
                session, scene_id, self.master_id, SceneClockAdvance(seconds=90), self.map_id,
            )
            await session.commit()

        self.assertEqual(clock.elapsed_seconds, 150)

    async def test_clocks_of_scenes_are_independent(self):
        first = await self._scene()
        second = await self._scene()

        async with self.sessions() as session:
            await clock_service.advance_scene_clock(
                session, first, self.master_id, SceneClockAdvance(seconds=300), self.map_id,
            )
            await session.commit()

        async with self.sessions() as session:
            first_clock = await clock_service.read_scene_clock(
                session, first, self.master_id, self.map_id,
            )
            second_clock = await clock_service.read_scene_clock(
                session, second, self.master_id, self.map_id,
            )

        self.assertEqual(first_clock.elapsed_seconds, 300)
        self.assertIsNone(second_clock)

    async def test_set_overrides_value(self):
        scene_id = await self._scene()

        async with self.sessions() as session:
            await clock_service.advance_scene_clock(
                session, scene_id, self.master_id, SceneClockAdvance(seconds=300), self.map_id,
            )
            await session.commit()

        async with self.sessions() as session:
            clock = await clock_service.set_scene_clock(
                session, scene_id, self.master_id,
                SceneClockSet(elapsed_seconds=7200, reason="мастер поправил"),
                self.map_id,
            )
            await session.commit()

        self.assertEqual(clock.elapsed_seconds, 7200)
        self.assertEqual(clock.last_reason, "мастер поправил")

    async def test_set_rejects_over_limit(self):
        with self.assertRaises(Exception):
            SceneClockSet(elapsed_seconds=SCENE_CLOCK_MAX_SECONDS + 1)

    async def test_advance_rejects_negative(self):
        with self.assertRaises(Exception):
            SceneClockAdvance(seconds=-5)

    async def test_advance_denied_for_non_master(self):
        scene_id = await self._scene()

        async with self.sessions() as session:
            with self.assertRaises(errors.MapAccessDenied):
                await clock_service.advance_scene_clock(
                    session, scene_id, self.other_id,
                    SceneClockAdvance(seconds=60), self.map_id,
                )

    async def test_read_denied_for_non_master(self):
        scene_id = await self._scene()

        async with self.sessions() as session:
            with self.assertRaises(errors.MapAccessDenied):
                await clock_service.read_scene_clock(
                    session, scene_id, self.other_id, self.map_id,
                )

    async def test_foreign_map_id_not_found(self):
        scene_id = await self._scene()

        async with self.sessions() as session:
            with self.assertRaises(errors.MapEntityNotFound):
                await clock_service.advance_scene_clock(
                    session, scene_id, self.master_id,
                    SceneClockAdvance(seconds=60), uuid4(),
                )

    # ------------------------------------------------------------------ #
    #  Бой
    # ------------------------------------------------------------------ #

    async def test_advance_blocked_during_combat(self):
        scene_id = await self._scene(self.session_id)

        async with self.sessions() as session:
            await session.execute(
                insert(_TRACKERS).values(
                    session_id=self.session_id,
                    turn_order_json=[{"name": "Герой"}],
                    order_mode="sequential",
                    current_index=0,
                    round_number=1,
                    is_active=True,
                )
            )
            await session.commit()

        async with self.sessions() as session:
            with self.assertRaises(errors.MapStateConflict):
                await clock_service.advance_scene_clock(
                    session, scene_id, self.master_id,
                    SceneClockAdvance(seconds=60), self.map_id,
                )

    async def test_set_allowed_during_combat(self):
        """Мастер может корректировать время и во время боя."""
        scene_id = await self._scene(self.session_id)

        async with self.sessions() as session:
            await session.execute(
                insert(_TRACKERS).values(
                    session_id=self.session_id,
                    turn_order_json=[{"name": "Герой"}],
                    order_mode="sequential",
                    current_index=0,
                    round_number=1,
                    is_active=True,
                )
            )
            await session.commit()

        async with self.sessions() as session:
            clock = await clock_service.set_scene_clock(
                session, scene_id, self.master_id,
                SceneClockSet(elapsed_seconds=42, reason="правка мастера"),
                self.map_id,
            )
            await session.commit()

        self.assertEqual(clock.elapsed_seconds, 42)

    async def test_scene_without_session_advances(self):
        scene_id = await self._scene()

        async with self.sessions() as session:
            clock = await clock_service.advance_scene_clock(
                session, scene_id, self.master_id,
                SceneClockAdvance(seconds=30), self.map_id,
            )
            await session.commit()

        self.assertEqual(clock.elapsed_seconds, 30)

    # ------------------------------------------------------------------ #
    #  Игровое время эффектов
    # ------------------------------------------------------------------ #

    async def test_scene_time_advances_effect_duration(self):
        """Длительность в минутах движется вместе со шкалой сцены."""
        scene_id = await self._scene()
        sheet_id = await self._sheet()
        await self._token(scene_id, sheet_id)
        await self._effect(sheet_id, 3, "minutes")

        async with self.sessions() as session:
            await clock_service.advance_scene_clock(
                session, scene_id, self.master_id,
                SceneClockAdvance(seconds=60, reason="привал"), self.map_id,
            )
            await session.commit()

        (effect,) = await self._effects(sheet_id)
        self.assertEqual(effect.status, "active")
        self.assertEqual(effect.game_seconds_elapsed, 60)

        async with self.sessions() as session:
            await clock_service.advance_scene_clock(
                session, scene_id, self.master_id,
                SceneClockAdvance(seconds=60, reason="привал"), self.map_id,
            )
            await session.commit()

        (effect,) = await self._effects(sheet_id)
        self.assertEqual(effect.status, "active")
        self.assertEqual(effect.game_seconds_elapsed, 120)

        async with self.sessions() as session:
            await clock_service.advance_scene_clock(
                session, scene_id, self.master_id,
                SceneClockAdvance(seconds=60, reason="привал"), self.map_id,
            )
            await session.commit()

        (effect,) = await self._effects(sheet_id)
        self.assertEqual(effect.status, "withdrawn")
        self.assertEqual(effect.game_seconds_elapsed, 180)

    async def test_scene_time_expires_hour_duration(self):
        scene_id = await self._scene()
        sheet_id = await self._sheet()
        await self._token(scene_id, sheet_id)
        await self._effect(sheet_id, 1, "hours")

        async with self.sessions() as session:
            await clock_service.advance_scene_clock(
                session, scene_id, self.master_id,
                SceneClockAdvance(seconds=3599, reason="долгий путь"), self.map_id,
            )
            await session.commit()

        (effect,) = await self._effects(sheet_id)
        self.assertEqual(effect.status, "active")

        async with self.sessions() as session:
            await clock_service.advance_scene_clock(
                session, scene_id, self.master_id,
                SceneClockAdvance(seconds=1, reason="долгий путь"), self.map_id,
            )
            await session.commit()

        (effect,) = await self._effects(sheet_id)
        self.assertEqual(effect.status, "withdrawn")
        self.assertEqual(effect.game_seconds_elapsed, 3600)

    async def test_scene_time_does_not_expire_round_duration(self):
        """Раунды и ходы течением игрового времени не снимаются."""
        scene_id = await self._scene()
        sheet_id = await self._sheet()
        await self._token(scene_id, sheet_id)
        await self._effect(sheet_id, 1, "rounds")

        async with self.sessions() as session:
            await clock_service.advance_scene_clock(
                session, scene_id, self.master_id,
                SceneClockAdvance(seconds=3600, reason="привал"), self.map_id,
            )
            await session.commit()

        (effect,) = await self._effects(sheet_id)
        self.assertEqual(effect.status, "active")
        self.assertEqual(effect.rounds_elapsed, 0)

    async def test_scene_time_does_not_touch_other_scene_sheet(self):
        first = await self._scene()
        second = await self._scene()
        first_sheet = await self._sheet()
        second_sheet = await self._sheet()
        await self._token(first, first_sheet)
        await self._token(second, second_sheet)
        await self._effect(second_sheet, 1, "minutes")

        async with self.sessions() as session:
            await clock_service.advance_scene_clock(
                session, first, self.master_id,
                SceneClockAdvance(seconds=3600, reason="привал"), self.map_id,
            )
            await session.commit()

        (effect,) = await self._effects(second_sheet)
        self.assertEqual(effect.status, "active")
        self.assertEqual(effect.game_seconds_elapsed, 0)

    async def test_sheet_without_token_is_not_ticked(self):
        """Вне сцены время не течёт: лист без токена на сцене не двигается."""
        scene_id = await self._scene()
        sheet_id = await self._sheet()
        await self._effect(sheet_id, 1, "minutes")

        async with self.sessions() as session:
            await clock_service.advance_scene_clock(
                session, scene_id, self.master_id,
                SceneClockAdvance(seconds=3600, reason="привал"), self.map_id,
            )
            await session.commit()

        (effect,) = await self._effects(sheet_id)
        self.assertEqual(effect.status, "active")
        self.assertEqual(effect.game_seconds_elapsed, 0)

    async def test_duplicate_token_ticks_once(self):
        scene_id = await self._scene()
        sheet_id = await self._sheet()
        await self._token(scene_id, sheet_id)
        await self._token(scene_id, sheet_id)
        await self._effect(sheet_id, 1, "minutes")

        async with self.sessions() as session:
            await clock_service.advance_scene_clock(
                session, scene_id, self.master_id,
                SceneClockAdvance(seconds=60, reason="привал"), self.map_id,
            )
            await session.commit()

        (effect,) = await self._effects(sheet_id)
        self.assertEqual(effect.game_seconds_elapsed, 60)

    async def test_manual_correction_does_not_tick_effects(self):
        """Ручная правка шкалы — не течение времени: длительность стоит."""
        scene_id = await self._scene()
        sheet_id = await self._sheet()
        await self._token(scene_id, sheet_id)
        await self._effect(sheet_id, 1, "hours")

        async with self.sessions() as session:
            await clock_service.set_scene_clock(
                session, scene_id, self.master_id,
                SceneClockSet(elapsed_seconds=7200, reason="мастер поправил"),
                self.map_id,
            )
            await session.commit()

        async with self.sessions() as session:
            clock = await clock_service.read_scene_clock(
                session, scene_id, self.master_id, self.map_id,
            )

        (effect,) = await self._effects(sheet_id)
        self.assertEqual(clock.elapsed_seconds, 7200)
        self.assertEqual(effect.status, "active")
        self.assertEqual(effect.game_seconds_elapsed, 0)

    # ------------------------------------------------------------------ #
    #  Схема
    # ------------------------------------------------------------------ #

    async def test_scheme_rejects_negative_elapsed(self):
        scene_id = await self._scene()

        with self.assertRaises(IntegrityError):
            async with self.sessions.begin() as session:
                await session.execute(
                    text(
                        "INSERT INTO game_scene_clocks (scene_id, elapsed_seconds) "
                        "VALUES (:scene, -1)"
                    ),
                    {"scene": scene_id},
                )

    async def test_scene_clock_deleted_with_scene(self):
        scene_id = await self._scene()

        async with self.sessions() as session:
            await clock_service.advance_scene_clock(
                session, scene_id, self.master_id, SceneClockAdvance(seconds=10), self.map_id,
            )
            await session.commit()

        async with self.sessions() as session:
            await scenes.delete_scene(session, scene_id, self.master_id, self.map_id)
            await session.commit()

        async with self.sessions() as session:
            remaining = (
                await session.execute(
                    select(SceneClock).where(SceneClock.scene_id == scene_id)
                )
            ).scalar_one_or_none()

        self.assertIsNone(remaining)