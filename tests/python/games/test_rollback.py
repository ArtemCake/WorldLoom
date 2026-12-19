# tests/python/games/test_rollback.py

"""Интеграционные тесты отката игровой сессии на PostgreSQL (ТЗ §8, ПР-24).

Проверяют правила отката: игровые реплики удаляются из игровой истории во
всех каналах сессии, реплики пользователей сохраняются, остаётся только
факт отката без перечня отменённых действий; откат доступен только мастеру
открытой сессии.
"""

from __future__ import annotations

import os
import unittest
from uuid import uuid4

from sqlalchemy import insert, select, text, update
from sqlalchemy.engine import make_url
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.pool import NullPool

from backend.app.infrastructure.database.model_registry import configure_models

configure_models()

from backend.app.modules.catalog.models.worldbuilding import NPC
from backend.app.modules.game_systems.models.game_systems import GameSystem
from backend.app.modules.games import errors
from backend.app.modules.games.models.communication import Chat, Message
from backend.app.modules.games.models.lobby import Game, Party, Session as GameSession
from backend.app.modules.games.models.rollback import GameRollback
from backend.app.modules.games.routers import chat as chat_router
from backend.app.modules.games.routers import rollback as rollback_router
from backend.app.modules.games.schemas.chat import ChatCreate, MessageCreate
from backend.app.modules.games.schemas.rollback import RollbackCreate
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
_PARTIES = Party.__table__
_SESSIONS = GameSession.__table__
_MESSAGES = Message.__table__
_ROLLBACKS = GameRollback.__table__


class RollbackRouterTests(PostgresTestCase):
    """Тесты отката сессии: реплики, права, факт отката."""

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

        self.schema = f"wl_rollback_{uuid4().hex}"
        self.master_id = uuid4()
        self.member_id = uuid4()
        self.other_member_id = uuid4()
        self.outsider_id = uuid4()
        self.system_id = uuid4()
        self.game_id = uuid4()
        self.session_id = uuid4()
        self.npc_id = None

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
            await connection.execute(USER_INSERT_SQL, user_values(self.member_id))
            await connection.execute(USER_INSERT_SQL, user_values(self.other_member_id))
            await connection.execute(USER_INSERT_SQL, user_values(self.outsider_id))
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
                insert(_PARTIES).values(
                    id=uuid4(),
                    game_id=self.game_id,
                    user_id=self.member_id,
                    role_in_game="player",
                    is_active=True,
                )
            )
            await connection.execute(
                insert(_PARTIES).values(
                    id=uuid4(),
                    game_id=self.game_id,
                    user_id=self.other_member_id,
                    role_in_game="player",
                    is_active=True,
                )
            )
            await connection.execute(
                insert(_SESSIONS).values(
                    id=self.session_id,
                    game_id=self.game_id,
                    title="Сессия теста",
                    is_active=True,
                )
            )

        async with self.sessions() as session:
            npc = NPC(
                system_id=self.system_id,
                name="Свидетель отката",
                armor_class=10,
                hit_points=5,
                ability_scores={},
                is_active=True,
                visibility_scope="public",
            )
            session.add(npc)
            await session.commit()
            self.npc_id = npc.id

    async def cleanup_database(self):
        if self.engine is not None:
            await self.engine.dispose()

        try:
            async with self.admin_engine.begin() as connection:
                await connection.execute(text(f'DROP SCHEMA IF EXISTS "{self.schema}" CASCADE'))
        finally:
            await self.admin_engine.dispose()

    async def _create_channel(self, *, name: str, is_global: bool = True,
                              chat_type: str = "global"):
        async with self.sessions() as session:
            channel = await chat_router.create_chat_channel(
                self.session_id,
                ChatCreate(name=name, chat_type=chat_type, is_global=is_global),
                self.master_id,
                session,
            )
            return channel.id

    async def _post_user(self, channel_id, content: str, actor_id=None):
        async with self.sessions() as session:
            message = await chat_router.post_message(
                self.session_id,
                channel_id,
                MessageCreate(content=content),
                actor_id if actor_id is not None else self.member_id,
                session,
            )
            return message.id

    async def _post_npc(self, channel_id, content: str):
        async with self.sessions() as session:
            message = await chat_router.post_message(
                self.session_id,
                channel_id,
                MessageCreate(content=content, is_from_npc=True, npc_id=self.npc_id),
                self.master_id,
                session,
            )
            return message.id

    async def _remaining_contents(self):
        async with self.sessions() as session:
            return (
                await session.execute(select(_MESSAGES.c.content).order_by(_MESSAGES.c.created_at))
            ).scalars().all()

    # ------------------------------------------------------------------ #
    #  Правила отката
    # ------------------------------------------------------------------ #

    async def test_rollback_removes_game_messages_and_keeps_user_messages(self):
        """Откат во всех каналах: игровые реплики удалены, пользовательские сохранены."""
        global_channel = await self._create_channel(name="Общий")
        scene_channel = await self._create_channel(name="Сцена", is_global=False, chat_type="scene")

        before_user = await self._post_user(global_channel, "Реплика до отката")
        before_npc = await self._post_npc(global_channel, "Голос НПС до отката")
        anchor = await self._post_npc(global_channel, "Выбранное действие")
        after_npc = await self._post_npc(global_channel, "Голос НПС после")
        after_user = await self._post_user(global_channel, "Пользователь после", self.other_member_id)
        scene_npc = await self._post_npc(scene_channel, "Голос НПС на сцене")
        # сценический канал доступен только мастеру: пользовательскую реплику
        # туда публикует сам мастер, но она остаётся пользовательской (sender_id)
        scene_user = await self._post_user(scene_channel, "Пользователь на сцене", self.master_id)

        async with self.sessions() as session:
            fact = await rollback_router.rollback_session(
                self.session_id,
                RollbackCreate(before_message_id=anchor),
                self.master_id,
                session,
            )

        async with self.sessions() as session:
            remaining = {
                row["id"]
                for row in (await session.execute(select(_MESSAGES.c.id))).mappings().all()
            }

        # якорь и последующие игровые реплики удалены во всех каналах сессии
        self.assertNotIn(anchor, remaining)
        self.assertNotIn(after_npc, remaining)
        self.assertNotIn(scene_npc, remaining)
        # реплики пользователей и более ранние игровые реплики сохранены
        self.assertIn(before_user, remaining)
        self.assertIn(before_npc, remaining)
        self.assertIn(after_user, remaining)
        self.assertIn(scene_user, remaining)

        # остаётся только факт отката: кто, когда и какую сессию откатил
        self.assertEqual(fact.session_id, self.session_id)
        self.assertEqual(fact.actor_id, self.master_id)

        async with self.sessions() as session:
            stored = (
                await session.execute(select(_ROLLBACKS).where(_ROLLBACKS.c.id == fact.id))
            ).mappings().one_or_none()

        self.assertIsNotNone(stored)
        self.assertEqual(stored["session_id"], self.session_id)
        self.assertEqual(stored["actor_id"], self.master_id)

        # факт отката не хранит перечень отменённых действий (ТЗ §8)
        self.assertEqual(set(_ROLLBACKS.c.keys()), {"id", "session_id", "actor_id", "created_at"})

    async def test_rollback_to_user_message_keeps_user_history(self):
        """Якорь — реплика пользователя: она сохраняется, игровые после неё удаляются."""
        channel = await self._create_channel(name="Общий")
        anchor = await self._post_user(channel, "Выбранное действие пользователя")
        await self._post_npc(channel, "Голос НПС после")

        async with self.sessions() as session:
            await rollback_router.rollback_session(
                self.session_id,
                RollbackCreate(before_message_id=anchor),
                self.master_id,
                session,
            )

        self.assertEqual(await self._remaining_contents(), ["Выбранное действие пользователя"])

    # ------------------------------------------------------------------ #
    #  Права и границы отката
    # ------------------------------------------------------------------ #

    async def test_rollback_denied_for_member(self):
        channel = await self._create_channel(name="Общий")
        anchor = await self._post_user(channel, "Действие")

        async with self.sessions() as session:
            with self.assertRaises(errors.GameAccessDenied):
                await rollback_router.rollback_session(
                    self.session_id,
                    RollbackCreate(before_message_id=anchor),
                    self.member_id,
                    session,
                )

    async def test_rollback_denied_for_closed_session(self):
        """Закрытые сессии не откатываются (ТЗ §8)."""
        channel = await self._create_channel(name="Общий")
        anchor = await self._post_user(channel, "Действие")

        async with self.sessions() as session:
            await session.execute(
                update(_SESSIONS).where(_SESSIONS.c.id == self.session_id).values(is_active=False)
            )
            await session.commit()

        async with self.sessions() as session:
            with self.assertRaises(errors.GameStateConflict):
                await rollback_router.rollback_session(
                    self.session_id,
                    RollbackCreate(before_message_id=anchor),
                    self.master_id,
                    session,
                )

    async def test_rollback_anchor_from_other_session(self):
        """Якорь из другой сессии не принимается и чужая история не меняется."""
        async with self.sessions() as session:
            other = GameSession(game_id=self.game_id, title="Другая сессия", is_active=True)
            session.add(other)
            await session.commit()
            other_id = other.id

        async with self.sessions() as session:
            channel = await chat_router.create_chat_channel(
                other_id, ChatCreate(name="Общий"), self.master_id, session
            )
            channel_id = channel.id

        async with self.sessions() as session:
            message = await chat_router.post_message(
                other_id, channel_id, MessageCreate(content="Чужое действие"), self.master_id, session
            )
            foreign_anchor = message.id

        async with self.sessions() as session:
            with self.assertRaises(errors.GameNotFound):
                await rollback_router.rollback_session(
                    self.session_id,
                    RollbackCreate(before_message_id=foreign_anchor),
                    self.master_id,
                    session,
                )

        async with self.sessions() as session:
            stored = (
                await session.execute(select(_MESSAGES).where(_MESSAGES.c.id == foreign_anchor))
            ).mappings().one_or_none()

        self.assertIsNotNone(stored)