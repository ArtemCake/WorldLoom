# tests/python/users/test_friends_service.py

"""Интеграционные тесты сервиса друзей на PostgreSQL.

Проверяют: создание заявки, запрет на самого себя, повтор заявки,
принятие (обе стороны accepted), отклонение, отзыв, удаление друга
и изоляция чужих связей.
"""

from __future__ import annotations

import os
import unittest
from uuid import uuid4

from sqlalchemy import text
from sqlalchemy.engine import make_url
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.pool import NullPool

from backend.app.infrastructure.database.model_registry import configure_models

configure_models()

from backend.app.modules.users.errors import (
    FriendConflict,
    FriendNotFound,
    SelfFriendForbidden,
)
from backend.app.modules.users.services.friends import (
    accept_friendship,
    cancel_friend_request,
    decline_friend_request,
    list_friends,
    list_incoming_requests,
    list_outgoing_requests,
    remove_friend,
    request_friendship,
)
from tests.python.rules.pg_support import (
    USER_INSERT_SQL,
    PostgresTestCase,
    apply_migrations,
    require_connection,
    user_values,
)


class FriendsServiceTests(PostgresTestCase):
    """Тесты сервиса друзей."""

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

        self.schema = f"wl_friends_{uuid4().hex}"
        self.alice = uuid4()
        self.bob = uuid4()
        self.carol = uuid4()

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
            await connection.execute(USER_INSERT_SQL, user_values(self.alice))
            await connection.execute(USER_INSERT_SQL, user_values(self.bob))
            await connection.execute(USER_INSERT_SQL, user_values(self.carol))

    async def cleanup_database(self):
        if self.engine is not None:
            await self.engine.dispose()

        try:
            async with self.admin_engine.begin() as connection:
                await connection.execute(text(f'DROP SCHEMA IF EXISTS "{self.schema}" CASCADE'))
        finally:
            await self.admin_engine.dispose()

    async def _request(self, sender, target):
        async with self.sessions() as session:
            link = await request_friendship(session, sender, target)
            await session.commit()
            return link

    # ------------------------------------------------------------------ #
    #  Заявка
    # ------------------------------------------------------------------ #

    async def test_request_creates_pending(self):
        link = await self._request(self.alice, self.bob)
        self.assertEqual(link.status, "pending")

    async def test_request_self_rejected(self):
        async with self.sessions() as session:
            with self.assertRaises(SelfFriendForbidden):
                await request_friendship(session, self.alice, self.alice)

    async def test_request_duplicate_rejected(self):
        await self._request(self.alice, self.bob)

        async with self.sessions() as session:
            with self.assertRaises(FriendConflict):
                await request_friendship(session, self.alice, self.bob)

    async def test_request_reverse_rejected(self):
        """Зеркальная заявка (от получателя обратно) тоже отклоняется."""
        await self._request(self.alice, self.bob)

        async with self.sessions() as session:
            with self.assertRaises(FriendConflict):
                await request_friendship(session, self.bob, self.alice)

    async def test_request_unknown_target_rejected(self):
        async with self.sessions() as session:
            with self.assertRaises(FriendNotFound):
                await request_friendship(session, self.alice, uuid4())

    # ------------------------------------------------------------------ #
    #  Принятие
    # ------------------------------------------------------------------ #

    async def test_accept_makes_both_accepted(self):
        await self._request(self.alice, self.bob)

        async with self.sessions() as session:
            await accept_friendship(session, self.bob, self.alice)
            await session.commit()

        async with self.sessions() as session:
            alice_friends = await list_friends(session, self.alice)
            bob_friends = await list_friends(session, self.bob)

        self.assertEqual([f.user_id for f in alice_friends], [self.bob])
        self.assertEqual([f.user_id for f in bob_friends], [self.alice])

    async def test_accept_wrong_recipient_rejected(self):
        """Только адресат может принять заявку."""
        await self._request(self.alice, self.bob)

        async with self.sessions() as session:
            with self.assertRaises(FriendNotFound):
                await accept_friendship(session, self.carol, self.alice)

    # ------------------------------------------------------------------ #
    #  Отклонение и отзыв
    # ------------------------------------------------------------------ #

    async def test_decline_removes_incoming(self):
        await self._request(self.alice, self.bob)

        async with self.sessions() as session:
            await decline_friend_request(session, self.bob, self.alice)
            await session.commit()

        async with self.sessions() as session:
            incoming = await list_incoming_requests(session, self.bob)
            outgoing = await list_outgoing_requests(session, self.alice)

        self.assertEqual(incoming, [])
        self.assertEqual(outgoing, [])

    async def test_cancel_removes_outgoing(self):
        await self._request(self.alice, self.bob)

        async with self.sessions() as session:
            await cancel_friend_request(session, self.alice, self.bob)
            await session.commit()

        async with self.sessions() as session:
            outgoing = await list_outgoing_requests(session, self.alice)

        self.assertEqual(outgoing, [])

    # ------------------------------------------------------------------ #
    #  Удаление друга
    # ------------------------------------------------------------------ #

    async def test_remove_friend_clears_both_sides(self):
        await self._request(self.alice, self.bob)

        async with self.sessions() as session:
            await accept_friendship(session, self.bob, self.alice)
            await session.commit()

        async with self.sessions() as session:
            await remove_friend(session, self.alice, self.bob)
            await session.commit()

        async with self.sessions() as session:
            alice_friends = await list_friends(session, self.alice)
            bob_friends = await list_friends(session, self.bob)

        self.assertEqual(alice_friends, [])
        self.assertEqual(bob_friends, [])

    async def test_remove_nonfriend_rejected(self):
        async with self.sessions() as session:
            with self.assertRaises(FriendNotFound):
                await remove_friend(session, self.alice, self.bob)

    # ------------------------------------------------------------------ #
    #  Списки
    # ------------------------------------------------------------------ #

    async def test_pending_not_in_friends(self):
        """Неоткрытая заявка не появляется в списке друзей."""
        await self._request(self.alice, self.bob)

        async with self.sessions() as session:
            alice_friends = await list_friends(session, self.alice)
            bob_friends = await list_friends(session, self.bob)

        self.assertEqual(alice_friends, [])
        self.assertEqual(bob_friends, [])

    async def test_incoming_and_outgoing_lists(self):
        await self._request(self.alice, self.bob)

        async with self.sessions() as session:
            incoming = await list_incoming_requests(session, self.bob)
            outgoing = await list_outgoing_requests(session, self.alice)

        self.assertEqual(len(incoming), 1)
        self.assertEqual(incoming[0].from_user_id, self.alice)
        self.assertEqual(len(outgoing), 1)
        self.assertEqual(outgoing[0].to_user_id, self.bob)

    async def test_carol_cannot_see_alice_bob_request(self):
        """Чужая заявка не видна третьему."""
        await self._request(self.alice, self.bob)

        async with self.sessions() as session:
            incoming = await list_incoming_requests(session, self.carol)
            outgoing = await list_outgoing_requests(session, self.carol)

        self.assertEqual(incoming, [])
        self.assertEqual(outgoing, [])


if __name__ == "__main__":
    unittest.main()
