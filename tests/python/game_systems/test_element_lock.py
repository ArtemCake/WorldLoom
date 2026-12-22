# tests/python/game_systems/test_element_lock.py

"""Сессионные блокировки элементов черновика системы (ПР-07, ОЭ-12, ТЗ §4.1).

Блокировка элемента живёт между транзакциями: у неё есть владелец и срок
удержания. Она освобождается владельцем либо истекает по сроку. Пока элемент
удерживает один редактор, другой не может ни занять элемент, ни записать его
черновик; правка другого элемента того же черновика остаётся доступной.
"""

from __future__ import annotations
import os
import unittest
from datetime import datetime, timedelta, timezone
from uuid import uuid4

from sqlalchemy import insert, select, text
from sqlalchemy.engine import make_url
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.pool import NullPool

from backend.app.infrastructure.database.model_registry import configure_models
from backend.app.modules.game_systems import errors
from backend.app.modules.game_systems.models.element_lock import GameSystemElementLock
from backend.app.modules.game_systems.models.game_systems import GameSystem
from backend.app.modules.game_systems.models.system_versions import (
    GameSystemMechanicDraft,
    GameSystemTextDraft,
)
from backend.app.modules.game_systems.schemas.game_system_versions import (
    GameSystemMechanicDraftUpdate,
    GameSystemTextDraftUpdate,
)
from backend.app.modules.game_systems.services import (
    element_lock_service,
    mechanic_service,
    text_service,
)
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
_LOCKS = GameSystemElementLock.__table__


def mechanic_profile(level: int) -> dict:
    """Числовой профиль механики; level различает правки редакторов."""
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


class ElementLockPostgreSQLTests(PostgresTestCase):
    """Сессионные блокировки элемента: владелец, срок, освобождение, страж записи."""

    async def asyncSetUp(self):
        url = database_url()
        await require_connection(url)

        self.schema = f"wl_lock_{uuid4().hex}"
        self.first_id = uuid4()
        self.rival_id = uuid4()
        self.system_id = uuid4()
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
            await connection.execute(USER_INSERT_SQL, user_values(self.first_id))
            await connection.execute(USER_INSERT_SQL, user_values(self.rival_id))

            values = system_values(system_id=self.system_id)
            await connection.execute(
                insert(_SYSTEMS).values(
                    id=values["id"],
                    name=values["name"],
                    slug=values["slug"],
                    rules_engine_version="1.0",
                    owner_id=self.first_id,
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

    async def cleanup_database(self):
        if self.engine is not None:
            await self.engine.dispose()

        try:
            async with self.admin_engine.begin() as connection:
                await connection.execute(text(f'DROP SCHEMA IF EXISTS "{self.schema}" CASCADE'))
        finally:
            await self.admin_engine.dispose()

    # ---------- инфраструктура ----------

    async def acquire(self, element: str, owner_id, hold_seconds: int | None = None):
        async with self.sessions.begin() as session:
            return await element_lock_service.acquire(
                session, self.system_id, element, owner_id, hold_seconds
            )

    async def state(self, element: str):
        async with self.sessions() as session:
            return await element_lock_service.get_state(session, self.system_id, element)

    async def release(self, element: str, owner_id):
        async with self.sessions.begin() as session:
            return await element_lock_service.release(
                session, self.system_id, element, owner_id
            )

    async def insert_expired_lock(self, element: str, owner_id) -> None:
        """Вставить блокировку с истёкшим сроком напрямую."""
        now = datetime.now(timezone.utc)
        async with self.sessions.begin() as session:
            await session.execute(
                insert(_LOCKS).values(
                    id=uuid4(),
                    system_id=self.system_id,
                    element=element,
                    owner_id=owner_id,
                    acquired_at=now - timedelta(minutes=10),
                    expires_at=now - timedelta(minutes=5),
                )
            )

    async def save_mechanic(self, level: int, revision: int, actor_id=None):
        async with self.sessions.begin() as session:
            return await mechanic_service.update_mechanic_draft(
                session,
                self.system_id,
                GameSystemMechanicDraftUpdate(
                    expected_revision=revision,
                    mechanic=mechanic_profile(level),
                ),
                actor_id=actor_id,
            )

    async def save_text(self, label: str, revision: int, actor_id=None):
        async with self.sessions.begin() as session:
            return await text_service.update_text_draft(
                session,
                self.system_id,
                GameSystemTextDraftUpdate(
                    expected_revision=revision,
                    text=text_profile(label),
                ),
                actor_id=actor_id,
            )

    async def read_revisions(self) -> tuple[int, int]:
        async with self.sessions() as session:
            mechanic = await session.execute(
                select(_MECHANIC_DRAFTS.c.revision).where(
                    _MECHANIC_DRAFTS.c.system_id == self.system_id
                )
            )
            text_rows = await session.execute(
                select(_TEXT_DRAFTS.c.revision).where(
                    _TEXT_DRAFTS.c.system_id == self.system_id
                )
            )
            return mechanic.scalar_one(), text_rows.scalar_one()

    # ---------- захват и владелец ----------

    async def test_acquire_returns_owner_and_expiry(self):
        """Захват элемента возвращает владельца и срок удержания."""
        before = datetime.now(timezone.utc)
        lock = await self.acquire(element_lock_service.ELEMENT_MECHANIC, self.first_id, 120)

        self.assertEqual(lock.owner_id, self.first_id)
        self.assertEqual(lock.element, element_lock_service.ELEMENT_MECHANIC)
        self.assertGreater(lock.expires_at, before + timedelta(seconds=100))
        self.assertIsNotNone(await self.state(element_lock_service.ELEMENT_MECHANIC))

    async def test_rival_cannot_acquire_held_element(self):
        """Занятый элемент не отдаётся другому редактору, пока срок не истёк."""
        await self.acquire(element_lock_service.ELEMENT_MECHANIC, self.first_id, 120)

        with self.assertRaises(errors.GameSystemRulesConflict):
            await self.acquire(element_lock_service.ELEMENT_MECHANIC, self.rival_id, 120)

        current = await self.state(element_lock_service.ELEMENT_MECHANIC)
        self.assertEqual(current.owner_id, self.first_id)

    async def test_same_owner_acquire_extends_hold(self):
        """Повторный захват тем же владельцем продлевает срок удержания."""
        first = await self.acquire(element_lock_service.ELEMENT_MECHANIC, self.first_id, 60)
        second = await self.acquire(element_lock_service.ELEMENT_MECHANIC, self.first_id, 300)

        self.assertEqual(second.owner_id, self.first_id)
        self.assertGreater(second.expires_at, first.expires_at)

    async def test_release_by_owner_frees_element(self):
        """Освобождение владельцем снимает блокировку и открывает элемент другому."""
        await self.acquire(element_lock_service.ELEMENT_MECHANIC, self.first_id, 120)

        released = await self.release(element_lock_service.ELEMENT_MECHANIC, self.first_id)

        self.assertTrue(released)
        self.assertIsNone(await self.state(element_lock_service.ELEMENT_MECHANIC))

        lock = await self.acquire(element_lock_service.ELEMENT_MECHANIC, self.rival_id, 120)
        self.assertEqual(lock.owner_id, self.rival_id)

    async def test_release_by_other_editor_rejected(self):
        """Освободить блокировку может только её владелец."""
        await self.acquire(element_lock_service.ELEMENT_MECHANIC, self.first_id, 120)

        with self.assertRaises(errors.GameSystemRulesConflict):
            await self.release(element_lock_service.ELEMENT_MECHANIC, self.rival_id)

        current = await self.state(element_lock_service.ELEMENT_MECHANIC)
        self.assertEqual(current.owner_id, self.first_id)

    async def test_expired_lock_allows_another_editor(self):
        """Истёкшая блокировка считается отсутствующей и не мешает новому владельцу."""
        await self.insert_expired_lock(element_lock_service.ELEMENT_MECHANIC, self.first_id)

        self.assertIsNone(await self.state(element_lock_service.ELEMENT_MECHANIC))

        lock = await self.acquire(element_lock_service.ELEMENT_MECHANIC, self.rival_id, 120)
        self.assertEqual(lock.owner_id, self.rival_id)

    async def test_elements_are_independent(self):
        """Блокировка механики не мешает занять текстовый элемент."""
        await self.acquire(element_lock_service.ELEMENT_MECHANIC, self.first_id, 120)

        lock = await self.acquire(element_lock_service.ELEMENT_TEXT, self.rival_id, 120)

        self.assertEqual(lock.owner_id, self.rival_id)
        self.assertEqual(
            (await self.state(element_lock_service.ELEMENT_MECHANIC)).owner_id,
            self.first_id,
        )

    async def test_unknown_element_rejected(self):
        """Блокировать можно только механику или текст."""
        with self.assertRaises(errors.GameSystemRulesConflict):
            await self.acquire("something", self.first_id, 120)

    async def test_hold_seconds_bounds(self):
        """Срок удержания вне допустимых границ отклоняется."""
        with self.assertRaises(errors.GameSystemRulesConflict):
            await self.acquire(element_lock_service.ELEMENT_MECHANIC, self.first_id, 1)

        with self.assertRaises(errors.GameSystemRulesConflict):
            await self.acquire(element_lock_service.ELEMENT_MECHANIC, self.first_id, 100000)

    # ---------- страж записи черновика ----------

    async def test_guard_blocks_rival_editor_write(self):
        """Чужая живая блокировка запрещает запись элемента."""
        await self.acquire(element_lock_service.ELEMENT_MECHANIC, self.first_id, 120)

        with self.assertRaises(errors.GameSystemRulesConflict):
            await self.save_mechanic(2, 1, actor_id=self.rival_id)

        self.assertEqual(await self.read_revisions(), (1, 1))

    async def test_guard_allows_owner_write(self):
        """Владелец блокировки может записать элемент."""
        await self.acquire(element_lock_service.ELEMENT_MECHANIC, self.first_id, 120)

        saved = await self.save_mechanic(2, 1, actor_id=self.first_id)

        self.assertEqual(saved.revision, 2)

    async def test_guard_leaves_other_element_editable(self):
        """Блокировка механики не мешает другому редактору писать текст."""
        await self.acquire(element_lock_service.ELEMENT_MECHANIC, self.first_id, 120)

        saved = await self.save_text("Глава", 1, actor_id=self.rival_id)

        self.assertEqual(saved.revision, 2)
        self.assertEqual(await self.read_revisions(), (1, 2))

    async def test_expired_lock_does_not_block_write(self):
        """Истёкшая блокировка не мешает записи другим редактором."""
        await self.insert_expired_lock(element_lock_service.ELEMENT_MECHANIC, self.first_id)

        saved = await self.save_mechanic(2, 1, actor_id=self.rival_id)

        self.assertEqual(saved.revision, 2)

    async def test_write_without_actor_blocked_by_held_lock(self):
        """Автор без идентификатора не обходит живую блокировку элемента."""
        await self.acquire(element_lock_service.ELEMENT_TEXT, self.first_id, 120)

        with self.assertRaises(errors.GameSystemRulesConflict):
            await self.save_text("Глава", 1, actor_id=None)

    # ---------- схема ----------

    async def test_unique_constraint_one_lock_per_element(self):
        """На один элемент системы допускается одна блокировка."""
        now = datetime.now(timezone.utc)
        async with self.sessions() as session:
            await session.execute(
                insert(_LOCKS).values(
                    id=uuid4(),
                    system_id=self.system_id,
                    element=element_lock_service.ELEMENT_MECHANIC,
                    owner_id=self.first_id,
                    acquired_at=now,
                    expires_at=now + timedelta(minutes=5),
                )
            )
            with self.assertRaises(IntegrityError):
                await session.execute(
                    insert(_LOCKS).values(
                        id=uuid4(),
                        system_id=self.system_id,
                        element=element_lock_service.ELEMENT_MECHANIC,
                        owner_id=self.rival_id,
                        acquired_at=now,
                        expires_at=now + timedelta(minutes=5),
                    )
                )
            await session.rollback()

    async def test_cascade_delete_system_removes_locks(self):
        """Удаление системы снимает её блокировки элементов."""
        await self.acquire(element_lock_service.ELEMENT_MECHANIC, self.first_id, 120)

        async with self.sessions() as session:
            await session.execute(
                text(f"DELETE FROM game_systems WHERE id = '{self.system_id}'")
            )
            await session.commit()

            locks = (
                await session.execute(
                    select(_LOCKS).where(_LOCKS.c.system_id == self.system_id)
                )
            ).all()

        self.assertEqual(len(locks), 0)


if __name__ == "__main__":
    unittest.main()