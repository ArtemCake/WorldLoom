# tests/python/games/test_dice_idempotency.py

"""Идемпотентность бросков (ТЗ §6.3).

ТЗ: «Повтор доставки не является новым действием или перебросом».
Ключ запроса в броске даёт возврат исхода вместо второго броска.

Сценарии:
* повтор с тем же ключом возвращает тот же результат и не создаёт запись;
* новый ключ создаёт новый бросок;
* без ключа повтор остаётся обычным броском;
* ключ ограничен автором: чужой ключ не перехватывает результат;
* схема блокирует дубль в обход сервиса;
* скрытый бросок мастера повторяется без побочных эффектов.
"""

from __future__ import annotations

import os
import unittest
from uuid import uuid4

from sqlalchemy import insert, select, text
from sqlalchemy.engine import make_url
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.pool import NullPool

from backend.app.infrastructure.database.model_registry import configure_models
from backend.app.modules.games.models.lobby import DiceRoll, Game, Party, Session as GameSession
from backend.app.modules.games.schemas.dice import DiceRollIn
from backend.app.modules.games.services.dice_service import roll_dice
from backend.app.modules.game_systems.models.game_systems import GameSystem
from tests.python.rules.pg_support import (
    USER_INSERT_SQL,
    PostgresTestCase,
    apply_migrations,
    require_connection,
    system_values,
    user_values,
)


configure_models()

SYSTEMS = GameSystem.__table__
GAMES = Game.__table__
PARTIES = Party.__table__
SESSIONS = GameSession.__table__
ROLLS = DiceRoll.__table__


def database_url():
    raw = os.environ.get("WORLDLOOM_RULES_TEST_URL")

    if not raw:
        raise unittest.SkipTest("Нет WORLDLOOM_RULES_TEST_URL")

    url = make_url(raw)

    if url.drivername != "postgresql+asyncpg":
        raise RuntimeError("Должен использоваться postgresql+asyncpg")

    if not url.database or not url.database.endswith(("_test", "_tests")):
        raise RuntimeError("Имя базы должно оканчиваться на _test или _tests")

    return url


class DiceIdempotencyTests(PostgresTestCase):
    """Повтор доставки броска не создаёт новый бросок."""

    async def asyncSetUp(self):
        url = database_url()
        await require_connection(url)

        self.schema = f"wl_dice_{uuid4().hex}"
        self.master_id = uuid4()
        self.member_id = uuid4()
        self.system_id = uuid4()
        self.game_id = uuid4()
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

            for identifier in (self.master_id, self.member_id):
                await connection.execute(USER_INSERT_SQL, user_values(identifier))

            values = system_values(system_id=self.system_id)
            await connection.execute(
                text(
                    "INSERT INTO game_systems (id, name, slug, rules_engine_version, is_active) "
                    "VALUES (:id, :name, :slug, '1.0', true)"
                ),
                values,
            )
            await connection.execute(
                insert(GAMES).values(
                    id=self.game_id,
                    system_id=self.system_id,
                    master_id=self.master_id,
                    title=f"Игра {uuid4().hex[:8]}",
                    status="active",
                    privacy_level="private",
                )
            )
            await connection.execute(
                insert(PARTIES).values(
                    id=uuid4(),
                    game_id=self.game_id,
                    user_id=self.member_id,
                    role_in_game="player",
                    is_active=True,
                )
            )
            await connection.execute(
                insert(SESSIONS).values(
                    id=self.session_id,
                    game_id=self.game_id,
                    title="Сессия теста",
                    is_active=True,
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

    # ---------- инфраструктура ----------

    async def roll(self, *, formula="1d20", request_id=None, roller_id=None, hidden=False):
        async with self.sessions.begin() as session:
            return await roll_dice(
                session,
                self.session_id,
                roller_id or self.master_id,
                None,
                DiceRollIn(formula=formula, request_id=request_id, is_gm_hidden=hidden),
            )

    async def roll_count(self, request_id=None):
        statement = select(ROLLS.c.id).where(ROLLS.c.session_id == self.session_id)

        if request_id is not None:
            statement = statement.where(ROLLS.c.request_id == request_id)

        async with self.sessions() as session:
            return len((await session.execute(statement)).all())

    # ---------- идемпотентность ----------

    async def test_repeat_returns_same_roll(self):
        """Повтор с тем же ключом возвращает тот же бросок и не создаёт запись."""
        key = uuid4()

        first = await self.roll(request_id=key)
        second = await self.roll(request_id=key)

        self.assertEqual(first.id, second.id)
        self.assertEqual(first.result_total, second.result_total)
        self.assertEqual(first.individual_results, second.individual_results)
        self.assertEqual(await self.roll_count(key), 1)

    async def test_repeat_keeps_original_formula(self):
        """Повтор не перебрасывает даже при другой формуле в запросе."""
        key = uuid4()

        first = await self.roll(formula="1d20", request_id=key)
        second = await self.roll(formula="2d6", request_id=key)

        self.assertEqual(first.id, second.id)
        self.assertEqual(second.formula, "1d20")

    async def test_new_key_creates_new_roll(self):
        """Новый ключ — новый бросок."""
        first = await self.roll(request_id=uuid4())
        second = await self.roll(request_id=uuid4())

        self.assertNotEqual(first.id, second.id)
        self.assertEqual(await self.roll_count(), 2)

    async def test_without_key_repeats_are_separate_rolls(self):
        """Без ключа каждый вызов остаётся обычным броском."""
        first = await self.roll()
        second = await self.roll()

        self.assertNotEqual(first.id, second.id)
        self.assertEqual(await self.roll_count(), 2)

    async def test_key_is_scoped_by_roller(self):
        """Один ключ у разных авторов даёт разные броски."""
        key = uuid4()

        master_roll = await self.roll(request_id=key, roller_id=self.master_id)
        member_roll = await self.roll(request_id=key, roller_id=self.member_id)

        self.assertNotEqual(master_roll.id, member_roll.id)
        self.assertEqual(await self.roll_count(key), 2)

    async def test_schema_blocks_duplicate_request(self):
        """Частичный уникальный индекс блокирует дубль в обход сервиса."""
        key = uuid4()
        await self.roll(request_id=key)

        async with self.sessions.begin() as session:
            with self.assertRaises(IntegrityError):
                await session.execute(
                    insert(ROLLS).values(
                        id=uuid4(),
                        session_id=self.session_id,
                        roller_id=self.master_id,
                        formula="1d20",
                        result_total=10,
                        individual_results=[10],
                        is_gm_hidden=False,
                        request_id=key,
                    )
                )

    async def test_null_keys_are_not_unique(self):
        """Броски без ключа не ограничены уникальностью."""
        await self.roll()
        await self.roll()

        self.assertEqual(await self.roll_count(), 2)

    async def test_hidden_roll_repeats(self):
        """Скрытый бросок мастера повторяется без второго результата."""
        key = uuid4()

        first = await self.roll(request_id=key, hidden=True)
        second = await self.roll(request_id=key, hidden=True)

        self.assertEqual(first.id, second.id)
        self.assertTrue(second.is_gm_hidden)
        self.assertEqual(await self.roll_count(key), 1)

    async def test_repeat_visible_in_history_once(self):
        """История сессии содержит повтор только одной записью."""
        key = uuid4()
        await self.roll(request_id=key)
        await self.roll(request_id=key)

        async with self.sessions() as session:
            rows = (
                await session.execute(
                    select(ROLLS.c.id).where(ROLLS.c.session_id == self.session_id)
                )
            ).all()

        self.assertEqual(len(rows), 1)


if __name__ == "__main__":
    unittest.main()
