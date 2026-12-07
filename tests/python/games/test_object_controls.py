# tests/python/games/test_object_controls.py

"""ПР-10: временное управление персонажем/НПС (ТЗ §6.2).

ТЗ: «Мастер управляет любым персонажем и может временно передать
персонажа или НПС другому игроку, назначить срок и отозвать доступ.
У одного персонажа одновременно один управляющий игрок; один игрок
может управлять несколькими объектами. При истечении срока управление
возвращается владельцу».

Сценарии:
* выдать может только мастер;
* себе нельзя, не-участнику и забаненному — отказ;
* срок в прошлом — отказ;
* лист должен принадлежать игре;
* один active-контроль на лист;
* истёкший контроль автоматически закрывается при новой выдаче;
* отзыв мастером;
* истечение срока → expired;
* управляющий видит свои выдачи;
* мастер видит все выдачи игры;
* после истечения управление возвращается.
"""

from __future__ import annotations

import os
import unittest
from datetime import datetime, timedelta, timezone
from uuid import UUID, uuid4

from sqlalchemy import select, text
from sqlalchemy.engine import make_url
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.pool import NullPool

from backend.app.infrastructure.database.model_registry import configure_models

configure_models()

from backend.app.modules.characters.models import CharacterSheet
from backend.app.modules.games import errors
from backend.app.modules.games.models.lobby import GameObjectControl
from backend.app.modules.games.schemas.lobby import ObjectControlGrant
from backend.app.modules.games.services import lobby_service
from tests.python.rules.pg_support import (
    USER_INSERT_SQL,
    PostgresTestCase,
    apply_migrations,
    require_connection,
    system_values,
    user_values,
)

CONTROLS = GameObjectControl.__table__


def database_url():
    raw = os.environ.get("WORLDLOOM_RULES_TEST_URL")
    if not raw:
        raise unittest.SkipTest("Не задан WORLDLOOM_RULES_TEST_URL")
    url = make_url(raw)
    if url.drivername != "postgresql+asyncpg":
        raise RuntimeError("Для тестов требуется подключение postgresql+asyncpg")
    if not url.database or not url.database.endswith(("_test", "_tests")):
        raise RuntimeError("Имя БД должно заканчиваться на _test или _tests")
    return url


class GameObjectControlTests(PostgresTestCase):
    """Временное управление: выдача, отзыв, срок и права."""

    async def asyncSetUp(self):
        url = database_url()
        await require_connection(url)

        self.schema = f"wl_p10oc_{uuid4().hex}"
        self.master_id = uuid4()
        self.player1_id = uuid4()
        self.player2_id = uuid4()
        self.stranger_id = uuid4()
        self.engine = None
        self.admin_engine = create_async_engine(url, poolclass=NullPool, hide_parameters=True)
        self.addAsyncCleanup(self.cleanup_database)

        async with self.admin_engine.begin() as connection:
            await connection.execute(text(f'CREATE SCHEMA "{self.schema}"'))

        self.engine = create_async_engine(
            url,
            poolclass=NullPool,
            hide_parameters=True,
            isolation_level="READ COMMITTED",
            connect_args={"server_settings": {
                "search_path": self.schema,
                "lock_timeout": "5000",
                "statement_timeout": "10000",
            }},
        )
        self.sessions = async_sessionmaker(self.engine, expire_on_commit=False)

        async with self.engine.begin() as connection:
            await connection.run_sync(apply_migrations)

            for identifier in (self.master_id, self.player1_id, self.player2_id, self.stranger_id):
                await connection.execute(USER_INSERT_SQL, user_values(identifier))

    async def cleanup_database(self):
        if self.engine is not None:
            await self.engine.dispose()
        try:
            async with self.admin_engine.begin() as connection:
                await connection.execute(text(f'DROP SCHEMA IF EXISTS "{self.schema}" CASCADE'))
        finally:
            await self.admin_engine.dispose()

    # ─── инфраструктура ────────────────────────────────────────────────────

    async def create_game(self) -> UUID:
        """Игра с системой и мастером."""
        game_id = uuid4()

        async with self.sessions.begin() as session:
            system_id = uuid4()
            values = system_values(system_id)
            await session.execute(
                text(
                    "INSERT INTO game_systems (id, name, slug, rules_engine_version, is_active) "
                    "VALUES (:id, :name, :slug, '1.0', true)"
                ),
                values,
            )
            await session.execute(
                text(
                    "INSERT INTO games (id, master_id, system_id, rules_version_id, "
                    "title, status, campaign_format, privacy_level, "
                    "is_homebrew_allowed, next_map_number) "
                    "VALUES (:id, :master, :sys, NULL, :title, :status, :camp, :priv, :hb, :nm)"
                ),
                {
                    "id": game_id,
                    "master": self.master_id,
                    "sys": system_id,
                    "title": f"Игра {uuid4().hex[:8]}",
                    "status": "active",
                    "camp": "campaign",
                    "priv": "invite_only",
                    "hb": False,
                    "nm": 1,
                },
            )

        return game_id

    async def call(self, operation, *args, **kwargs):
        async with self.sessions.begin() as session:
            return await operation(session, *args, **kwargs)

    async def fails(self, error, operation, *args, **kwargs):
        with self.assertRaises(error):
            await self.call(operation, *args, **kwargs)

    async def add_member(self, game_id, user_id, *, role="player", active=True):
        async with self.sessions.begin() as session:
            await session.execute(
                text(
                    "INSERT INTO party (id, game_id, user_id, role_in_game, is_active) "
                    "VALUES (:id, :game, :user, :role, :active)"
                ),
                {"id": uuid4(), "game": game_id, "user": user_id, "role": role, "active": active},
            )

    async def create_sheet(self, game_id, user_id=None):
        """Создать лист персонажа в игре."""
        sheet_id = uuid4()
        async with self.sessions.begin() as session:
            await session.execute(
                text(
                    "INSERT INTO character_sheets (id, player_id, game_id, state_json, revision, is_active_in_game) "
                    "VALUES (:id, :player, :game, NULL, 1, true)"
                ),
                {"id": sheet_id, "player": user_id or self.player1_id, "game": game_id},
            )
        return sheet_id

    async def expire_now(self, control_id):
        """Просрочить выдачу в обход сервиса: время идёт только вперёд."""
        async with self.sessions.begin() as session:
            await session.execute(
                text("UPDATE game_object_controls SET expires_at = now() - interval '1 minute' WHERE id = :id"),
                {"id": control_id},
            )

    async def grant(self, game_id, sheet_id, controller_id, *, expires_at=None, actor_id=None):
        return await self.call(
            lobby_service.grant_object_control,
            game_id,
            actor_id or self.master_id,
            ObjectControlGrant(sheet_id=sheet_id, controller_id=controller_id, expires_at=expires_at),
        )

    async def grant_fails(self, error, game_id, sheet_id, controller_id, *, expires_at=None, actor_id=None):
        await self.fails(
            error,
            lobby_service.grant_object_control,
            game_id,
            actor_id or self.master_id,
            ObjectControlGrant(sheet_id=sheet_id, controller_id=controller_id, expires_at=expires_at),
        )

    async def revoke(self, game_id, control_id, actor_id=None):
        return await self.call(
            lobby_service.revoke_object_control,
            game_id,
            control_id,
            actor_id or self.master_id,
        )

    async def active_count(self, game_id, sheet_id=None):
        async with self.sessions() as session:
            stmt = select(CONTROLS.c.id).where(
                CONTROLS.c.game_id == game_id,
                CONTROLS.c.status == "active",
            )
            if sheet_id:
                stmt = stmt.where(CONTROLS.c.sheet_id == sheet_id)
            return len((await session.execute(stmt)).all())

    async def control_rows(self, game_id):
        async with self.sessions() as session:
            rows = (await session.execute(
                select(CONTROLS.c.id, CONTROLS.c.status, CONTROLS.c.controller_id, CONTROLS.c.expires_at, CONTROLS.c.ended_at)
                .where(CONTROLS.c.game_id == game_id)
                .order_by(CONTROLS.c.created_at)
            )).all()
            return [(r.id, r.status, r.controller_id, r.expires_at, r.ended_at) for r in rows]

    async def prepared_game(self) -> UUID:
        """Игра + два участника + два листа."""
        game_id = await self.create_game()
        await self.add_member(game_id, self.player1_id)
        await self.add_member(game_id, self.player2_id)
        sheet1 = await self.create_sheet(game_id, self.player1_id)
        sheet2 = await self.create_sheet(game_id, self.player2_id)
        return game_id, sheet1, sheet2

    # ─── выдача ────────────────────────────────────────────────────────────

    async def test_only_master_can_grant(self):
        """Не мастер не может выдавать управление."""
        game_id, sheet1, _ = await self.prepared_game()

        await self.grant_fails(errors.GameAccessDenied, game_id, sheet1, self.player1_id, actor_id=self.player1_id)

    async def test_cannot_grant_self(self):
        """Мастер не может выдать управление себе."""
        game_id, sheet1, _ = await self.prepared_game()

        await self.grant_fails(errors.InvalidGameInput, game_id, sheet1, self.master_id)

    async def test_controller_must_be_active_member(self):
        """Управляющий должен быть активным участником."""
        game_id, sheet1, _ = await self.prepared_game()

        await self.grant_fails(errors.PartyMemberNotFound, game_id, sheet1, self.stranger_id)

    async def test_banned_cannot_control(self):
        """Забаненный участник не может управлять."""
        game_id, sheet1, _ = await self.prepared_game()
        banned_id = uuid4()
        async with self.sessions.begin() as session:
            await session.execute(USER_INSERT_SQL, user_values(banned_id))
            await session.execute(
                text(
                    "INSERT INTO party (id, game_id, user_id, role_in_game, is_active) "
                    "VALUES (:id, :game, :user, 'banned', true)"
                ),
                {"id": uuid4(), "game": game_id, "user": banned_id},
            )
        await self.grant_fails(errors.GameAccessDenied, game_id, sheet1, banned_id)

    async def test_sheet_must_belong_to_game(self):
        """Лист не из этой игры — отказ."""
        other_game_id = await self.create_game()
        sheet_id = await self.create_sheet(other_game_id, self.player1_id)
        game_id, sheet1, _ = await self.prepared_game()

        await self.grant_fails(errors.CharacterSheetNotFound, game_id, sheet_id, self.player2_id)

    async def test_deadline_must_be_future(self):
        """Срок в прошлом — отказ."""
        game_id, sheet1, _ = await self.prepared_game()
        past = datetime.now(timezone.utc) - timedelta(hours=1)

        await self.grant_fails(errors.InvalidGameInput, game_id, sheet1, self.player2_id, expires_at=past)

    async def test_default_deadline(self):
        """Без срока выдача живёт сутки."""
        game_id, sheet1, _ = await self.prepared_game()
        before = datetime.now(timezone.utc)

        control = await self.grant(game_id, sheet1, self.player2_id)

        self.assertEqual(control.status, "active")
        self.assertAlmostEqual(
            control.expires_at,
            before + timedelta(hours=24),
            delta=timedelta(seconds=5),
        )

    async def test_one_active_control_per_sheet(self):
        """Один active-контроль на лист: второй вызов → конфликт."""
        game_id, sheet1, _ = await self.prepared_game()

        await self.grant(game_id, sheet1, self.player2_id)

        await self.grant_fails(errors.GameStateConflict, game_id, sheet1, self.player1_id)

    # ─── отзыв ─────────────────────────────────────────────────────────────

    async def test_master_can_revoke(self):
        """Мастер отзывает выдачу до истечения."""
        game_id, sheet1, _ = await self.prepared_game()
        control = await self.grant(game_id, sheet1, self.player2_id)

        revoked = await self.revoke(game_id, control.id)

        self.assertEqual(revoked.status, "revoked")
        self.assertIsNotNone(revoked.ended_at)

    async def test_player_cannot_revoke(self):
        """Управляющий не может отозвать выдачу вместо мастера."""
        game_id, sheet1, _ = await self.prepared_game()
        control = await self.grant(game_id, sheet1, self.player1_id)

        await self.fails(errors.GameAccessDenied, lobby_service.revoke_object_control, game_id, control.id, self.player1_id)

    async def test_revoke_closed_control_fails(self):
        """Повторный отзыв закрытой выдачи → отказ."""
        game_id, sheet1, _ = await self.prepared_game()
        control = await self.grant(game_id, sheet1, self.player2_id)
        await self.revoke(game_id, control.id)

        await self.fails(errors.GameStateConflict, lobby_service.revoke_object_control, game_id, control.id, self.master_id)

    # ─── истечение срока ──────────────────────────────────────────────────

    async def test_expired_control_reopens_sheet(self):
        """Истёкшее управление закрывается и освобождает объект для новой выдачи."""
        game_id, sheet1, _ = await self.prepared_game()
        first = await self.grant(game_id, sheet1, self.player2_id)
        await self.expire_now(first.id)

        second = await self.grant(game_id, sheet1, self.player1_id)

        self.assertEqual(second.status, "active")
        self.assertNotEqual(first.id, second.id)
        statuses = {status for _, status, _, _, _ in await self.control_rows(game_id)}
        self.assertIn("expired", statuses)
        # Действующий управляющий остался один.
        self.assertEqual(await self.active_count(game_id, sheet1), 1)

    async def test_expired_control_not_visible_in_mine(self):
        """Просроченное управление не считается действующим."""
        game_id, sheet1, _ = await self.prepared_game()
        control = await self.grant(game_id, sheet1, self.player2_id)
        self.assertTrue(await self.call(lobby_service.is_object_controller, sheet1, self.player2_id))
        await self.expire_now(control.id)

        self.assertEqual(await self.call(lobby_service.list_controlled_objects, self.player2_id), [])
        self.assertFalse(await self.call(lobby_service.is_object_controller, sheet1, self.player2_id))

    async def test_other_player_is_not_controller(self):
        """Выдача адресована одному игроку: другие ею не пользуются."""
        game_id, sheet1, _ = await self.prepared_game()
        await self.grant(game_id, sheet1, self.player2_id)

        self.assertFalse(await self.call(lobby_service.is_object_controller, sheet1, self.player1_id))
        self.assertEqual(await self.call(lobby_service.list_controlled_objects, self.player1_id), [])

    # ─── выдачи ────────────────────────────────────────────────────────────

    async def test_controlled_objects_visible_to_controller(self):
        """Управляющий видит active-выдачи."""
        game_id, sheet1, sheet2 = await self.prepared_game()
        c1 = await self.grant(game_id, sheet1, self.player2_id)
        c2 = await self.grant(game_id, sheet2, self.player2_id)

        mine = await self.call(lobby_service.list_controlled_objects, self.player2_id)
        ids = {c.id for c in mine}
        self.assertIn(c1.id, ids)
        self.assertIn(c2.id, ids)

    async def test_controller_can_control_multiple_sheets(self):
        """Один игрок может управлять несколькими объектами."""
        game_id, sheet1, sheet2 = await self.prepared_game()

        await self.grant(game_id, sheet1, self.player2_id)
        await self.grant(game_id, sheet2, self.player2_id)

        self.assertEqual(await self.active_count(game_id, sheet1), 1)
        self.assertEqual(await self.active_count(game_id, sheet2), 1)
        mine = await self.call(lobby_service.list_controlled_objects, self.player2_id)
        self.assertEqual(len(mine), 2)

    async def test_master_sees_all_controls(self):
        """Мастер видит все выдачи игры, включая отозванные."""
        game_id, sheet1, sheet2 = await self.prepared_game()
        first = await self.grant(game_id, sheet1, self.player2_id)
        second = await self.grant(game_id, sheet2, self.player1_id)
        await self.revoke(game_id, second.id)

        controls = await self.call(lobby_service.list_object_controls, game_id, self.master_id)

        self.assertEqual({item.id for item in controls}, {first.id, second.id})
        self.assertEqual({item.status for item in controls}, {"active", "revoked"})

    async def test_non_master_cannot_see_controls(self):
        """Не мастер не видит выдачи управления."""
        game_id, sheet1, _ = await self.prepared_game()
        await self.grant(game_id, sheet1, self.player2_id)

        await self.fails(errors.GameAccessDenied, lobby_service.list_object_controls, game_id, self.player2_id)

    async def test_controlled_sheet_not_found_in_other_game(self):
        """Контроль чужого листа не добавляется."""
        game_id, sheet1, _ = await self.prepared_game()
        other_game = await self.create_game()
        other_sheet = await self.create_sheet(other_game, self.player1_id)

        await self.grant_fails(errors.CharacterSheetNotFound, game_id, other_sheet, self.player2_id)


if __name__ == "__main__":
    unittest.main()
