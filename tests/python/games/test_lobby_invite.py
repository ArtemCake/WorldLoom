# tests/python/games/test_lobby_invite.py

"""ПР-09: приглашение — срок, лимит, повтор токена.

Требование ТЗ: «заявка и приглашение».

Сценарии:
- Приглашение с истёкшим сроком отклоняется (при создании и при claim).
- Лимит uses_limit ограничивает количество claim-ов.
- Повторный claim одним и тем же токеном срабатывает, пока uses_current < uses_limit.
- Повторный claim тем же пользователем: party.is_active=True, без дублирования.
- Просроченный токен не работает.
"""

from __future__ import annotations

import os
import unittest
from datetime import datetime, timedelta, timezone
from uuid import uuid4

from sqlalchemy import select, text
from sqlalchemy.engine import make_url
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.pool import NullPool

from backend.app.infrastructure.database.model_registry import configure_models

configure_models()

from backend.app.modules.games.models.lobby import Game, Invite, Party
from backend.app.modules.games.schemas.lobby import InviteCreate
from backend.app.modules.games.services import lobby_service
from tests.python.rules.pg_support import (
    USER_INSERT_SQL,
    PostgresTestCase,
    apply_migrations,
    require_connection,
    system_values,
    user_values,
)

INVITES = Invite.__table__
PARTY = Party.__table__
GAMES = Game.__table__


# ═══════════════════════════════════════════════
# Database helpers
# ═══════════════════════════════════════════════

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


class InviteTests(PostgresTestCase):

    async def asyncSetUp(self):
        url = database_url()
        await require_connection(url)

        self.url = url
        self.schema = f"wl_p09_{uuid4().hex}"
        self.owner_id = uuid4()
        self.player_id = uuid4()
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
            await connection.execute(USER_INSERT_SQL, user_values(self.owner_id))
            await connection.execute(USER_INSERT_SQL, user_values(self.player_id))

    async def cleanup_database(self):
        if self.engine is not None:
            await self.engine.dispose()
        try:
            async with self.admin_engine.begin() as connection:
                await connection.execute(text(f'DROP SCHEMA IF EXISTS "{self.schema}" CASCADE'))
        finally:
            await self.admin_engine.dispose()

    # ─── инфраструктура ─────────────────────────────

    async def create_game(self, system_id, game_id=None, master_id=None):
        """Создать игру."""
        game_id = game_id or uuid4()
        if master_id is None:
            master_id = self.owner_id
        async with self.sessions.begin() as session:
            await session.execute(
                text(
                    "INSERT INTO game_systems (id, name, slug, rules_engine_version, is_active) "
                    "VALUES (:id, :name, :slug, '1.0', true)"
                ),
                system_values(system_id),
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
                    "master": master_id,
                    "sys": system_id,
                    "title": f"Игра {uuid4().hex[:8]}",
                    "status": "lobby",
                    "camp": "campaign",
                    "priv": "private",
                    "hb": False,
                    "nm": 0,
                },
            )
        return game_id

    # ─── тесты ───────────────────────────────────────

    async def test_create_invite_past_expiry_rejected(self):
        """Срок действия приглашения должен быть в будущем."""
        system_id = uuid4()
        game_id = await self.create_game(system_id)

        past = datetime.now(timezone.utc) - timedelta(hours=1)

        async with self.sessions.begin() as session:
            with self.assertRaises(Exception) as cm:
                await lobby_service.create_invite(
                    session, game_id, self.owner_id,
                    InviteCreate(expires_at=past)
                )
            self.assertIn("будущем", str(cm.exception))

    async def test_create_invite_valid_expiry_accepted(self):
        """Приглашение с будущим сроком создаётся."""
        system_id = uuid4()
        game_id = await self.create_game(system_id)
        future = datetime.now(timezone.utc) + timedelta(hours=1)

        async with self.sessions.begin() as session:
            invite = await lobby_service.create_invite(
                session, game_id, self.owner_id,
                InviteCreate(expires_at=future)
            )
            self.assertIsNotNone(invite)
            self.assertEqual(invite.expires_at, future)

    async def test_claim_expired_invite_rejected(self):
        """Приглашение с истёкшим сроком отклоняется при claim."""
        system_id = uuid4()
        game_id = await self.create_game(system_id)
        past = datetime.now(timezone.utc) - timedelta(hours=1)

        # Создаём валидное приглашение
        async with self.sessions.begin() as session:
            invite = await lobby_service.create_invite(
                session, game_id, self.owner_id,
                InviteCreate(
                    expires_at=datetime.now(timezone.utc) + timedelta(hours=1)
                )
            )

        # Меняем срок на прошедший
        async with self.sessions.begin() as session:
            await session.execute(
                text(
                    "UPDATE invites SET expires_at = :past WHERE token = :token"
                ),
                {"past": past, "token": invite.token},
            )

        # Claim должен отклонить
        with self.assertRaises(Exception) as cm:
            async with self.sessions() as session:
                await lobby_service.claim_invite(session, invite.token, self.player_id)
        self.assertIn("больше не действует", str(cm.exception))

    async def test_claim_single_use_limit(self):
        """Приглашение с uses_limit=1 расходуется за одну заявку."""
        system_id = uuid4()
        game_id = await self.create_game(system_id)

        async with self.sessions.begin() as session:
            invite = await lobby_service.create_invite(
                session, game_id, self.owner_id,
                InviteCreate(uses_limit=1)
            )

        # Первый claim успешен
        async with self.sessions.begin() as session:
            party = await lobby_service.claim_invite(
                session, invite.token, self.player_id
            )
            self.assertIsNotNone(party)

        # Повторный claim — срок ещё валиден, но uses_current=1 >= uses_limit=1
        with self.assertRaises(Exception) as cm:
            async with self.sessions() as session:
                await lobby_service.claim_invite(session, invite.token, uuid4())
        self.assertIn("больше не действует", str(cm.exception))

    async def test_claim_multi_use_limit(self):
        """Приглашение с uses_limit=3 позволяет три claim-а."""
        system_id = uuid4()
        game_id = await self.create_game(system_id)

        async with self.sessions.begin() as session:
            invite = await lobby_service.create_invite(
                session, game_id, self.owner_id,
                InviteCreate(uses_limit=3)
            )

        # Три разных пользователя
        uid1 = uuid4()
        uid2 = uuid4()
        uid3 = uuid4()

        # Добавляем пользователей
        async with self.sessions.begin() as session:
            await session.execute(USER_INSERT_SQL, user_values(uid1))
            await session.execute(USER_INSERT_SQL, user_values(uid2))
            await session.execute(USER_INSERT_SQL, user_values(uid3))

        async with self.sessions.begin() as session:
            p1 = await lobby_service.claim_invite(session, invite.token, uid1)
            self.assertIsNotNone(p1)

        async with self.sessions.begin() as session:
            p2 = await lobby_service.claim_invite(session, invite.token, uid2)
            self.assertIsNotNone(p2)

        async with self.sessions.begin() as session:
            p3 = await lobby_service.claim_invite(session, invite.token, uid3)
            self.assertIsNotNone(p3)

        # Четвёртый — uses_current=3 >= uses_limit=3
        with self.assertRaises(Exception):
            async with self.sessions() as session:
                await lobby_service.claim_invite(session, invite.token, uuid4())

    async def test_same_user_claim_uses_limit(self):
        """Повторный claim тем же пользователем: uses_current увеличивается."""
        system_id = uuid4()
        game_id = await self.create_game(system_id)

        async with self.sessions.begin() as session:
            invite = await lobby_service.create_invite(
                session, game_id, self.owner_id,
                InviteCreate(uses_limit=2)
            )

        # Первый claim
        async with self.sessions.begin() as session:
            p1 = await lobby_service.claim_invite(session, invite.token, self.player_id)
            self.assertIsNotNone(p1)

        # Второй claim тем же игроком — uses_current=2, party.is_active=True
        async with self.sessions.begin() as session:
            p2 = await lobby_service.claim_invite(session, invite.token, self.player_id)
            self.assertIsNotNone(p2)

        # Третий — uses_current=2 >= uses_limit=2
        with self.assertRaises(Exception):
            async with self.sessions() as session:
                await lobby_service.claim_invite(session, invite.token, self.player_id)

    async def test_invite_reuse_after_creation(self):
        """Приглашение не расходуется при создании."""
        system_id = uuid4()
        game_id = await self.create_game(system_id)

        async with self.sessions.begin() as session:
            invite = await lobby_service.create_invite(
                session, game_id, self.owner_id,
                InviteCreate(uses_limit=1)
            )
            # uses_current=0 после создания
            row = (await session.execute(
                select(Invite.uses_current).where(Invite.token == invite.token)
            )).scalar_one()
            self.assertEqual(row, 0)

        # Token всё ещё валиден для claim
        async with self.sessions.begin() as session:
            party = await lobby_service.claim_invite(session, invite.token, self.player_id)
            self.assertIsNotNone(party)
