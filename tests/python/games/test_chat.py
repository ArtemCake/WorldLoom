# tests/python/games/test_chat.py

"""Интеграционные тесты чата игровой сессии на PostgreSQL.

Проверяют, что write-операции действительно коммитятся, права мастера
на каналы и сообщения, видимость скрытых сообщений и валидацию ссылок.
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

from backend.app.modules.catalog.models.worldbuilding import NPC
from backend.app.modules.game_systems.models.game_systems import GameSystem
from backend.app.modules.games import errors
from backend.app.modules.games.models.communication import Chat, Message
from backend.app.modules.games.models.lobby import DiceRoll, Game, Party, Session as GameSession
from backend.app.modules.games.routers import chat as chat_router
from backend.app.modules.games.schemas.chat import ChatCreate, MessageCreate, MessageEdit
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
_CHATS = Chat.__table__
_MESSAGES = Message.__table__
_NPCS = NPC.__table__
_DICE_ROLLS = DiceRoll.__table__


class ChatRouterTests(PostgresTestCase):
    """Тесты чата: коммит, права, видимость."""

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

        self.schema = f"wl_chat_{uuid4().hex}"
        self.master_id = uuid4()
        self.member_id = uuid4()
        self.other_member_id = uuid4()
        self.outsider_id = uuid4()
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

    async def cleanup_database(self):
        if self.engine is not None:
            await self.engine.dispose()

        try:
            async with self.admin_engine.begin() as connection:
                await connection.execute(text(f'DROP SCHEMA IF EXISTS "{self.schema}" CASCADE'))
        finally:
            await self.admin_engine.dispose()

    async def _create_channel(self, *, name: str = "Общий", is_global: bool = True) -> str:
        async with self.sessions() as session:
            channel = await chat_router.create_chat_channel(
                self.session_id,
                ChatCreate(name=name, chat_type="global" if is_global else "private", is_global=is_global),
                self.master_id,
                session,
            )
            return str(channel.id)

    # ------------------------------------------------------------------ #
    #  Каналы
    # ------------------------------------------------------------------ #

    async def test_create_channel_is_committed(self):
        """Ключевая регрессия: без write_operation канал терялся."""
        channel_id = await self._create_channel()

        async with self.sessions() as session:
            stored = (
                await session.execute(select(_CHATS).where(_CHATS.c.id == channel_id))
            ).mappings().one_or_none()

        self.assertIsNotNone(stored)
        self.assertEqual(stored["session_id"], self.session_id)

    async def test_create_channel_denied_for_member(self):
        async with self.sessions() as session:
            with self.assertRaises(errors.GameAccessDenied):
                await chat_router.create_chat_channel(
                    self.session_id, ChatCreate(name="Чужой"), self.member_id, session
                )

    async def test_list_channels_hides_private_from_member(self):
        await self._create_channel(name="Публичный", is_global=True)
        await self._create_channel(name="Приватный", is_global=False)

        async with self.sessions() as session:
            master_channels = await chat_router.list_chat_channels(
                self.session_id, self.master_id, session
            )

        async with self.sessions() as session:
            member_channels = await chat_router.list_chat_channels(
                self.session_id, self.member_id, session
            )

        self.assertEqual({item.name for item in master_channels}, {"Публичный", "Приватный"})
        self.assertEqual({item.name for item in member_channels}, {"Публичный"})

    async def test_delete_channel_is_committed(self):
        channel_id = await self._create_channel()

        async with self.sessions() as session:
            await chat_router.delete_chat_channel(
                self.session_id, channel_id, self.master_id, session
            )

        async with self.sessions() as session:
            count = (
                await session.execute(
                    select(func.count()).select_from(_CHATS).where(_CHATS.c.id == channel_id)
                )
            ).scalar_one()

        self.assertEqual(count, 0)

    # ------------------------------------------------------------------ #
    #  Сообщения
    # ------------------------------------------------------------------ #

    async def test_post_message_is_committed(self):
        channel_id = await self._create_channel()

        async with self.sessions() as session:
            message = await chat_router.post_message(
                self.session_id,
                channel_id,
                MessageCreate(content="Привет"),
                self.member_id,
                session,
            )

        async with self.sessions() as session:
            stored = (
                await session.execute(select(_MESSAGES).where(_MESSAGES.c.id == message.id))
            ).mappings().one_or_none()

        self.assertIsNotNone(stored)
        self.assertEqual(stored["content"], "Привет")
        self.assertEqual(stored["sender_id"], self.member_id)

    async def test_post_message_from_npc_denied_for_member(self):
        channel_id = await self._create_channel()

        async with self.sessions() as session:
            with self.assertRaises(errors.GameAccessDenied):
                await chat_router.post_message(
                    self.session_id,
                    channel_id,
                    MessageCreate(content="Голос NPC", is_from_npc=True),
                    self.member_id,
                    session,
                )

    async def test_post_message_from_npc_allowed_for_master(self):
        channel_id = await self._create_channel()

        async with self.sessions() as session:
            npc = NPC(
                system_id=self.system_id,
                name="Старейшина",
                armor_class=10,
                hit_points=5,
                ability_scores={},
                is_active=True,
                visibility_scope="public",
            )
            session.add(npc)
            await session.commit()
            npc_id = npc.id

        async with self.sessions() as session:
            message = await chat_router.post_message(
                self.session_id,
                channel_id,
                MessageCreate(content="Голос NPC", is_from_npc=True, npc_id=npc_id),
                self.master_id,
                session,
            )

        self.assertIsNone(message.sender_id)
        self.assertEqual(message.npc_id, npc_id)

    async def test_post_message_unknown_npc(self):
        channel_id = await self._create_channel()

        async with self.sessions() as session:
            with self.assertRaises(errors.GameNotFound):
                await chat_router.post_message(
                    self.session_id,
                    channel_id,
                    MessageCreate(content="Голос", is_from_npc=True, npc_id=uuid4()),
                    self.master_id,
                    session,
                )

    async def test_post_message_foreign_dice_roll(self):
        channel_id = await self._create_channel()

        async with self.sessions() as session:
            other_session = GameSession(
                game_id=self.game_id, title="Другая сессия", is_active=True
            )
            session.add(other_session)
            await session.flush()
            roll = DiceRoll(
                session_id=other_session.id,
                roller_id=self.master_id,
                formula="1d20",
                individual_results=[10],
                result_total=10,
            )
            session.add(roll)
            await session.commit()
            roll_id = roll.id

        async with self.sessions() as session:
            with self.assertRaises(errors.GameNotFound):
                await chat_router.post_message(
                    self.session_id,
                    channel_id,
                    MessageCreate(content="Бросок", dice_roll_id=roll_id),
                    self.master_id,
                    session,
                )

    async def test_post_message_denied_for_outsider(self):
        channel_id = await self._create_channel()

        async with self.sessions() as session:
            with self.assertRaises(errors.GameAccessDenied):
                await chat_router.post_message(
                    self.session_id,
                    channel_id,
                    MessageCreate(content="Чужой"),
                    self.outsider_id,
                    session,
                )

    async def test_edit_message_sets_edited_at(self):
        channel_id = await self._create_channel()

        async with self.sessions() as session:
            message = await chat_router.post_message(
                self.session_id, channel_id, MessageCreate(content="Старое"), self.member_id, session
            )

        async with self.sessions() as session:
            edited = await chat_router.edit_message(
                self.session_id, channel_id, message.id, MessageEdit(content="Новое"), self.member_id, session
            )

        self.assertEqual(edited.content, "Новое")
        self.assertIsNotNone(edited.edited_at)

    async def test_edit_message_denied_for_other_member(self):
        channel_id = await self._create_channel()

        async with self.sessions() as session:
            message = await chat_router.post_message(
                self.session_id, channel_id, MessageCreate(content="Моё"), self.member_id, session
            )

        async with self.sessions() as session:
            with self.assertRaises(errors.GameAccessDenied):
                await chat_router.edit_message(
                    self.session_id, channel_id, message.id, MessageEdit(content="Чужое"), self.outsider_id, session
                )

    async def test_master_can_edit_any_message(self):
        channel_id = await self._create_channel()

        async with self.sessions() as session:
            message = await chat_router.post_message(
                self.session_id, channel_id, MessageCreate(content="Моё"), self.member_id, session
            )

        async with self.sessions() as session:
            edited = await chat_router.edit_message(
                self.session_id, channel_id, message.id, MessageEdit(content="Правка мастера"), self.master_id, session
            )

        self.assertEqual(edited.content, "Правка мастера")

    async def test_delete_message_hides_content(self):
        channel_id = await self._create_channel()

        async with self.sessions() as session:
            message = await chat_router.post_message(
                self.session_id, channel_id, MessageCreate(content="Удалить"), self.member_id, session
            )

        async with self.sessions() as session:
            await chat_router.delete_message(
                self.session_id, channel_id, message.id, self.member_id, session
            )

        async with self.sessions() as session:
            stored = (
                await session.execute(select(_MESSAGES).where(_MESSAGES.c.id == message.id))
            ).mappings().one_or_none()

        self.assertTrue(stored["deleted_for_players"])
        self.assertEqual(stored["content"], "")

    async def test_hidden_message_not_visible_to_other_member(self):
        channel_id = await self._create_channel()

        async with self.sessions() as session:
            message = await chat_router.post_message(
                self.session_id, channel_id, MessageCreate(content="Секрет"), self.member_id, session
            )

        async with self.sessions() as session:
            await chat_router.delete_message(
                self.session_id, channel_id, message.id, self.member_id, session
            )

        async with self.sessions() as session:
            visible_to_master = await chat_router.list_chat_messages(
                self.session_id, channel_id, self.master_id, session, limit=100, offset=0
            )

        async with self.sessions() as session:
            visible_to_other = await chat_router.list_chat_messages(
                self.session_id, channel_id, self.other_member_id, session, limit=100, offset=0
            )

        self.assertEqual(len(visible_to_master), 1)
        self.assertTrue(visible_to_master[0].deleted_for_players)
        self.assertEqual(visible_to_other, [])

    async def test_messages_scoped_to_channel(self):
        first = await self._create_channel(name="Первый")
        second = await self._create_channel(name="Второй")

        async with self.sessions() as session:
            await chat_router.post_message(
                self.session_id, first, MessageCreate(content="В первом"), self.master_id, session
            )

        async with self.sessions() as session:
            second_messages = await chat_router.list_chat_messages(
                self.session_id, second, self.master_id, session, limit=100, offset=0
            )

        self.assertEqual(second_messages, [])

    async def _end_session(self) -> None:
        """Закрыть игровую сессию: дальше она доступна только для чтения."""
        async with self.sessions() as session:
            await session.execute(
                text("UPDATE sessions SET is_active = false WHERE id = :sid"),
                {"sid": self.session_id},
            )
            await session.commit()

    async def _stored_message(self, message_id) -> dict:
        async with self.sessions() as session:
            return (
                await session.execute(select(_MESSAGES).where(_MESSAGES.c.id == message_id))
            ).mappings().one()

    # ------------------------------------------------------------------ #
    #  Удаление: своё и модерационное (ПР-50, ТЗ §14.2)
    # ------------------------------------------------------------------ #

    async def test_author_deletion_records_author_kind(self):
        channel_id = await self._create_channel()

        async with self.sessions() as session:
            message = await chat_router.post_message(
                self.session_id, channel_id, MessageCreate(content="Своё"), self.member_id, session
            )

        async with self.sessions() as session:
            await chat_router.delete_message(
                self.session_id, channel_id, message.id, self.member_id, session
            )

        stored = await self._stored_message(message.id)

        self.assertTrue(stored["deleted_for_players"])
        self.assertEqual(stored["content"], "")
        self.assertEqual(stored["deletion_kind"], "author")
        self.assertEqual(stored["deleted_by_id"], self.member_id)

    async def test_master_moderation_deletion_records_kind_and_actor(self):
        channel_id = await self._create_channel()

        async with self.sessions() as session:
            message = await chat_router.post_message(
                self.session_id, channel_id, MessageCreate(content="Чужое"), self.member_id, session
            )

        async with self.sessions() as session:
            await chat_router.delete_message(
                self.session_id, channel_id, message.id, self.master_id, session
            )

        stored = await self._stored_message(message.id)

        self.assertTrue(stored["deleted_for_players"])
        self.assertEqual(stored["deletion_kind"], "moderation")
        self.assertEqual(stored["deleted_by_id"], self.master_id)

    async def test_master_deleting_own_message_is_author_kind(self):
        channel_id = await self._create_channel()

        async with self.sessions() as session:
            message = await chat_router.post_message(
                self.session_id, channel_id, MessageCreate(content="Своё мастера"), self.master_id, session
            )

        async with self.sessions() as session:
            await chat_router.delete_message(
                self.session_id, channel_id, message.id, self.master_id, session
            )

        stored = await self._stored_message(message.id)

        self.assertEqual(stored["deletion_kind"], "author")
        self.assertEqual(stored["deleted_by_id"], self.master_id)

    async def test_npc_message_removal_is_moderation(self):
        channel_id = await self._create_channel()

        async with self.sessions() as session:
            npc = NPC(
                system_id=self.system_id,
                name="Страж",
                armor_class=10,
                hit_points=5,
                ability_scores={},
                is_active=True,
                visibility_scope="public",
            )
            session.add(npc)
            await session.commit()
            npc_id = npc.id

        async with self.sessions() as session:
            message = await chat_router.post_message(
                self.session_id,
                channel_id,
                MessageCreate(content="Реплика НПС", is_from_npc=True, npc_id=npc_id),
                self.master_id,
                session,
            )

        async with self.sessions() as session:
            await chat_router.delete_message(
                self.session_id, channel_id, message.id, self.master_id, session
            )

        stored = await self._stored_message(message.id)

        # Игровая реплика не имеет автора-пользователя, поэтому её снятие
        # мастером остаётся модерационным решением.
        self.assertIsNone(stored["sender_id"])
        self.assertEqual(stored["deletion_kind"], "moderation")
        self.assertEqual(stored["deleted_by_id"], self.master_id)

    async def test_member_cannot_delete_others_message(self):
        channel_id = await self._create_channel()

        async with self.sessions() as session:
            message = await chat_router.post_message(
                self.session_id, channel_id, MessageCreate(content="Чужое"), self.member_id, session
            )

        async with self.sessions() as session:
            with self.assertRaises(errors.GameAccessDenied):
                await chat_router.delete_message(
                    self.session_id, channel_id, message.id, self.other_member_id, session
                )

    async def test_deletion_kind_visible_in_read_model(self):
        channel_id = await self._create_channel()

        async with self.sessions() as session:
            message = await chat_router.post_message(
                self.session_id, channel_id, MessageCreate(content="Скрыть"), self.member_id, session
            )

        async with self.sessions() as session:
            await chat_router.delete_message(
                self.session_id, channel_id, message.id, self.master_id, session
            )

        async with self.sessions() as session:
            visible_to_master = await chat_router.list_chat_messages(
                self.session_id, channel_id, self.master_id, session, limit=100, offset=0
            )

        self.assertEqual(len(visible_to_master), 1)
        self.assertEqual(visible_to_master[0].deletion_kind, "moderation")
        self.assertEqual(visible_to_master[0].deleted_by_id, self.master_id)

    # ------------------------------------------------------------------ #
    #  Закрытая сессия: только чтение (ПР-50, ТЗ §14.2)
    # ------------------------------------------------------------------ #

    async def test_closed_session_rejects_channel_creation(self):
        await self._end_session()

        async with self.sessions() as session:
            with self.assertRaises(errors.GameStateConflict):
                await chat_router.create_chat_channel(
                    self.session_id,
                    ChatCreate(name="Поздно", chat_type="global", is_global=True),
                    self.master_id,
                    session,
                )

    async def test_closed_session_rejects_channel_deletion(self):
        channel_id = await self._create_channel()
        await self._end_session()

        async with self.sessions() as session:
            with self.assertRaises(errors.GameStateConflict):
                await chat_router.delete_chat_channel(
                    self.session_id, channel_id, self.master_id, session
                )

    async def test_closed_session_rejects_new_message(self):
        channel_id = await self._create_channel()
        await self._end_session()

        async with self.sessions() as session:
            with self.assertRaises(errors.GameStateConflict):
                await chat_router.post_message(
                    self.session_id, channel_id, MessageCreate(content="Поздно"), self.member_id, session
                )

    async def test_closed_session_allows_reading(self):
        channel_id = await self._create_channel()

        async with self.sessions() as session:
            await chat_router.post_message(
                self.session_id, channel_id, MessageCreate(content="До закрытия"), self.member_id, session
            )

        await self._end_session()

        async with self.sessions() as session:
            channels = await chat_router.list_chat_channels(self.session_id, self.member_id, session)

        async with self.sessions() as session:
            messages = await chat_router.list_chat_messages(
                self.session_id, channel_id, self.member_id, session, limit=100, offset=0
            )

        self.assertEqual(len(channels), 1)
        self.assertEqual(len(messages), 1)
        self.assertEqual(messages[0].content, "До закрытия")
