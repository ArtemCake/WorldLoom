# tests/python/game_systems/test_editor_block_conflict.py

"""Два редактора одного черновика: блокируется только свой элемент (ПР-07, ТЗ §4.1).

ТЗ §4.1: «Редакторы блокируют отдельный элемент, не весь черновик. Сервер
проверяет ревизию. ... Конфликт показывает различия и не стирает молча ввод;
при возврате редактор получает актуальное состояние».

Проверяется серверная половина требования:

* правка одного элемента не мешает правке другого элемента того же черновика,
  в том числе когда первый редактор ещё не завершил транзакцию;
* повторная запись того же элемента блокируется до конца транзакции автора;
* проигравший редактор получает конфликт ревизии, а принятая правка остаётся;
* перечитывание после конфликта отдаёт актуальное состояние, а не свой ввод.

Освобождение блокировки по сроку и владельцем (ОЭ-12) здесь не проверяется:
сессионных блокировок элемента на сервере нет, черновик удерживается только
время транзакции.
"""

from __future__ import annotations
import asyncio
import os
import unittest
from uuid import uuid4

from sqlalchemy import insert, select, text
from sqlalchemy.engine import make_url
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.pool import NullPool

from backend.app.infrastructure.database.model_registry import configure_models
from backend.app.modules.game_systems import errors
from backend.app.modules.game_systems.models.game_systems import GameSystem
from backend.app.modules.game_systems.models.system_versions import (
    GameSystemMechanicDraft,
    GameSystemTextDraft,
)
from backend.app.modules.game_systems.schemas.game_system_versions import (
    GameSystemMechanicDraftUpdate,
    GameSystemTextDraftUpdate,
)
from backend.app.modules.game_systems.services import mechanic_service, text_service
from tests.python.rules.pg_support import (
    USER_INSERT_SQL,
    PostgresTestCase,
    apply_migrations,
    require_connection,
    system_values,
    user_values,
)


configure_models()


_SYSTEMS = GameSystem.__table__
_MECHANIC_DRAFTS = GameSystemMechanicDraft.__table__
_TEXT_DRAFTS = GameSystemTextDraft.__table__

# Короткое ожидание блокировки для «второго редактора»: столько, чтобы тест
# не висел, и достаточно, чтобы не принять реальный простой за конфликт.
RIVAL_LOCK_TIMEOUT = "1200"


def mechanic_profile(level: int) -> dict:
    """Числовой профиль механики; level различает правки разных редакторов."""
    return {
        "schema_version": 1,
        "calculations": {
            "attributes": {
                "level": {"label": "Уровень", "min_value": 1, "max_value": 20},
            },
            "derived": {},
        },
        "initial_attributes": {"level": level},
        "resources": {},
    }


def text_profile(label: str) -> dict:
    """Текстовые правила с одной главой; метка различает правки."""
    return {
        "schema_version": 1,
        "chapters": {"core": {"label": label, "status": "draft", "fields": {}}},
    }


def database_url():
    raw = os.environ.get("WORLDLOOM_RULES_TEST_URL")

    if not raw:
        raise unittest.SkipTest("Нет WORLDLOOM_RULES_TEST_URL; PostgreSQL-проверки пропущены")

    url = make_url(raw)

    if url.drivername != "postgresql+asyncpg":
        raise RuntimeError("Для тестов требуется подключение postgresql+asyncpg")

    if not url.database or not url.database.endswith(("_test", "_tests")):
        raise RuntimeError("Имя отдельной тестовой БД должно заканчиваться на _test или _tests")

    return url


class EditorBlockConflictPostgreSQLTests(PostgresTestCase):
    """Конфликт редакторов на PostgreSQL: границы блокировки по элементам."""

    async def asyncSetUp(self):
        url = database_url()
        await require_connection(url)

        self.schema = f"wl_block_{uuid4().hex}"
        self.editor_id = uuid4()
        self.system_id = uuid4()
        self.engine = None
        self.rival_engine = None
        self.admin_engine = create_async_engine(url, poolclass=NullPool, hide_parameters=True)
        self.addAsyncCleanup(self.cleanup_database)

        async with self.admin_engine.begin() as connection:
            await connection.execute(text(f'CREATE SCHEMA "{self.schema}"'))

        self.engine = self.make_engine(url, self.schema, "5000")
        self.sessions = async_sessionmaker(self.engine, expire_on_commit=False)
        # Соединение второго редактора ждёт блокировку недолго: ожидание
        # дольше этого срока означает, что правка другого элемента мешает.
        self.rival_engine = self.make_engine(url, self.schema, RIVAL_LOCK_TIMEOUT)
        self.rival_sessions = async_sessionmaker(self.rival_engine, expire_on_commit=False)

        async with self.engine.begin() as connection:
            await connection.run_sync(apply_migrations)
            await connection.execute(USER_INSERT_SQL, user_values(self.editor_id))

            values = system_values(system_id=self.system_id)
            await connection.execute(
                insert(_SYSTEMS).values(
                    id=values["id"],
                    name=values["name"],
                    slug=values["slug"],
                    rules_engine_version="1.0",
                    owner_id=self.editor_id,
                    visibility_scope="private",
                    is_active=True,
                )
            )
            await connection.execute(
                insert(_MECHANIC_DRAFTS).values(
                    id=uuid4(),
                    system_id=self.system_id,
                    mechanic_json=mechanic_profile(1),
                    revision=1,
                )
            )
            await connection.execute(
                insert(_TEXT_DRAFTS).values(
                    id=uuid4(),
                    system_id=self.system_id,
                    text_json=text_profile("Черновик"),
                    revision=1,
                )
            )

    def make_engine(self, url, schema: str, lock_timeout: str):
        return create_async_engine(
            url,
            poolclass=NullPool,
            hide_parameters=True,
            isolation_level="READ COMMITTED",
            connect_args={
                "server_settings": {
                    "search_path": schema,
                    "lock_timeout": lock_timeout,
                    "statement_timeout": "10000",
                }
            },
        )

    async def cleanup_database(self):
        for engine in (self.engine, self.rival_engine):
            if engine is not None:
                await engine.dispose()

        try:
            async with self.admin_engine.begin() as connection:
                await connection.execute(text(f'DROP SCHEMA IF EXISTS "{self.schema}" CASCADE'))
        finally:
            await self.admin_engine.dispose()

    # ---------- инфраструктура ----------

    async def save_mechanic(self, level: int, revision: int, sessions=None):
        """Сохранить механику в отдельной транзакции и вернуть чтение."""
        maker = self.sessions if sessions is None else sessions

        async with maker.begin() as session:
            return await mechanic_service.update_mechanic_draft(
                session,
                self.system_id,
                GameSystemMechanicDraftUpdate(
                    expected_revision=revision,
                    mechanic=mechanic_profile(level),
                ),
            )

    async def save_text(self, label: str, revision: int, sessions=None):
        """Сохранить текстовые правила в отдельной транзакции."""
        maker = self.sessions if sessions is None else sessions

        async with maker.begin() as session:
            return await text_service.update_text_draft(
                session,
                self.system_id,
                GameSystemTextDraftUpdate(expected_revision=revision, text=text_profile(label)),
            )

    async def read_revisions(self) -> tuple[int, int]:
        """Текущие ревизии механики и текста."""
        async with self.sessions() as session:
            mechanic = await session.execute(
                select(_MECHANIC_DRAFTS.c.revision).where(
                    _MECHANIC_DRAFTS.c.system_id == self.system_id
                )
            )
            text_rows = await session.execute(
                select(_TEXT_DRAFTS.c.revision).where(_TEXT_DRAFTS.c.system_id == self.system_id)
            )

            return mechanic.scalar_one(), text_rows.scalar_one()

    async def hold_mechanic(self, level: int, started: asyncio.Event, release: asyncio.Event):
        """Сохранить механику и удерживать транзакцию до сигнала release.

        Так выглядит редактор, который правит элемент, не завершив сессию:
        блокировка обязана действовать только на его элемент.
        """
        async with self.sessions() as session:
            async with session.begin():
                await mechanic_service.update_mechanic_draft(
                    session,
                    self.system_id,
                    GameSystemMechanicDraftUpdate(
                        expected_revision=1, mechanic=mechanic_profile(level)
                    ),
                )
                started.set()
                await release.wait()

    async def run_against_held_mechanic(self, operation):
        """Выполнить правку вторым редактором, пока первый держит механику."""
        started = asyncio.Event()
        release = asyncio.Event()
        task = asyncio.create_task(self.hold_mechanic(7, started, release))
        await asyncio.wait_for(started.wait(), 15)

        try:
            result = await operation()
        finally:
            release.set()
            await task

        return result

    # ---------- элементы независимы ----------

    async def test_other_element_saves_while_first_writer_is_open(self):
        """Открытая правка механики не мешает сохранить текстовые правила."""
        saved = await self.run_against_held_mechanic(
            lambda: self.save_text("Глава второго редактора", 1, self.rival_sessions)
        )

        self.assertEqual(saved.revision, 2)
        self.assertEqual(await self.read_revisions(), (2, 2))

    async def test_elements_have_independent_revisions(self):
        """Ревизии элементов считаются раздельно: правка одного не трогает другой."""
        await self.save_mechanic(2, 1)

        self.assertEqual(await self.read_revisions(), (2, 1))

        await self.save_text("Глава", 1)

        self.assertEqual(await self.read_revisions(), (2, 2))

    async def test_conflict_on_one_element_leaves_other_editable(self):
        """Конфликт по механике не закрывает правку текста по прежней ревизии."""
        await self.save_mechanic(2, 1)

        with self.assertRaises(errors.GameSystemRulesConflict):
            await self.save_mechanic(3, 1)

        saved = await self.save_text("Глава после конфликта", 1)

        self.assertEqual(saved.revision, 2)
        self.assertEqual(await self.read_revisions(), (2, 2))

    # ---------- свой элемент защищён ----------

    async def test_same_element_stays_locked_until_author_commits(self):
        """Второй редактор того же элемента ждёт блокировку и не успевает записать."""
        with self.assertRaises(DBAPIError) as caught:
            await self.run_against_held_mechanic(
                lambda: self.save_mechanic(9, 1, self.rival_sessions)
            )

        self.assertIn("lock", str(caught.exception).lower())

    async def test_late_writer_gets_conflict_and_saved_edit_survives(self):
        """Принятая правка остаётся, а запоздалая запись отклоняется по ревизии."""
        accepted = await self.save_mechanic(4, 1)

        with self.assertRaises(errors.GameSystemRulesConflict):
            await self.save_mechanic(5, 1)

        async with self.sessions() as session:
            state = await mechanic_service.get_mechanic_draft(session, self.system_id)

        self.assertEqual(accepted.revision, 2)
        self.assertEqual(state.draft.revision, 2)
        self.assertEqual(state.draft.mechanic.initial_attributes["level"], 4)

    async def test_reload_after_conflict_returns_actual_state(self):
        """После конфликта редактор видит актуальное состояние элемента."""
        await self.save_mechanic(6, 1)

        async with self.sessions() as session:
            mechanic_state = await mechanic_service.get_mechanic_draft(session, self.system_id)
            text_state = await text_service.get_text_draft(session, self.system_id)

        self.assertEqual(mechanic_state.draft.revision, 2)
        self.assertEqual(
            mechanic_state.draft.mechanic.initial_attributes["level"], 6
        )
        # Текстовый элемент не менялся: его ревизия и содержимое прежние.
        self.assertEqual(text_state.draft.revision, 1)
        self.assertEqual(text_state.draft.text.chapters["core"].label, "Черновик")


if __name__ == "__main__":
    unittest.main()
