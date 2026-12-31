# tests/python/users/test_account_deletion_idempotency.py

"""ПР-33: повторный запуск операции удаления не даёт повторных изменений.

Требование ТЗ (§9, ПР-33): действия над аккаунтом владельца должны быть
безопасны к повтору — «без повторных изменений», а связанное содержимое
архивируется или удаляется по правилам архива (§9): кампании и использованные
публикации архивируются без передачи, неопубликованные разработки удаляются.

Фиксируем контракт сервиса:
1. Повторная деактивация отклоняется и не двигает ``deleted_at``.
2. Повторное безвозвратное удаление молча ничего не делает.
3. Безвозвратное удаление владельца не передаёт систему другому лицу:
   использованная карточка архивируется (``owner_id`` → NULL, делегированные
   права остаются за своими пользователями), кампания архивируется и не стирается.
4. Неопубликованная разработка без внешних ссылок удаляется.
5. Система со связанной производной архивируется (RESTRICT запрещает удаление).
6. Деактивация владельца не расширяет видимость системы и не трогает содержимое.
7. Самостоятельное удаление с неверным паролем или без действующей сессии не
   изменяет аккаунт.
"""

from __future__ import annotations

import os
import unittest
from uuid import UUID, uuid4

from sqlalchemy import select, text
from sqlalchemy.engine import make_url
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.pool import NullPool

from backend.app.infrastructure.database.model_registry import configure_models

configure_models()

from backend.app.modules.auth.services.passwords import hash_password
from backend.app.modules.game_systems.models.access import GameSystemAccessGrant
from backend.app.modules.game_systems.models.game_systems import GameSystem
from backend.app.modules.games.models.lobby import Game
from backend.app.modules.users.errors import CurrentPasswordInvalid, ProfileSessionExpired
from backend.app.modules.users.models.user import User
from backend.app.modules.users.services.account_deletion import (
    delete_current_account,
    hard_delete_user,
    soft_delete_user,
)
from backend.app.modules.users.services.users import get_user_by_id
from tests.python.rules.pg_support import PostgresTestCase, apply_migrations, require_connection, user_values

GRANTS = GameSystemAccessGrant.__table__
SYSTEMS = GameSystem.__table__
USERS = User.__table__
GAMES = Game.__table__
RACES = text("races")
CHARACTERS = text("characters")

PASSWORD = "Passw0rd1"
SESSION_TOKEN = "self-delete-session"

INSERT_USER_SQL = text(
    "INSERT INTO users (id, email_encrypted, email_hash, nickname, is_email_verified, "
    "is_active, is_2fa_enabled, password_hash) "
    "VALUES (:id, :email, :email_hash, :nickname, false, true, false, :password_hash)"
)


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


class AccountDeletionIdempotencyTests(PostgresTestCase):

    async def asyncSetUp(self):
        url = database_url()
        await require_connection(url)

        self.schema = f"wl_p33_{uuid4().hex}"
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

    async def cleanup_database(self):
        if self.engine is not None:
            await self.engine.dispose()
        try:
            async with self.admin_engine.begin() as connection:
                await connection.execute(text(f'DROP SCHEMA IF EXISTS "{self.schema}" CASCADE'))
        finally:
            await self.admin_engine.dispose()

    # ─── инфраструктура ─────────────────────────────

    async def create_user(self, *, password: str | None = PASSWORD) -> UUID:
        values = user_values()
        async with self.sessions.begin() as session:
            await session.execute(INSERT_USER_SQL, {**values, "password_hash": hash_password(password) if password else None})
        return values["id"]

    async def create_system(self, owner_id: UUID, *, visibility: str = "private",
                            origin_system_id: UUID | None = None) -> UUID:
        values = {"id": uuid4(), "name": f"Система {uuid4().hex[:12]}", "slug": f"system-{uuid4().hex}"}
        async with self.sessions.begin() as session:
            await session.execute(
                text("INSERT INTO game_systems (id, name, slug, rules_engine_version, is_active, owner_id, "
                     "visibility_scope, origin_system_id) VALUES (:id, :name, :slug, '1.0', true, :owner, "
                     ":visibility, :origin)"),
                {**values, "owner": owner_id, "visibility": visibility, "origin": origin_system_id},
            )
        return values["id"]

    async def create_game(self, master_id: UUID, system_id: UUID, *, status: str = "active") -> UUID:
        values = {"id": uuid4(), "title": f"Игра {uuid4().hex[:12]}"}
        async with self.sessions.begin() as session:
            await session.execute(
                text("INSERT INTO games (id, system_id, master_id, title, status, privacy_level, "
                     "is_homebrew_allowed) VALUES (:id, :system, :master, :title, :status, 'private', false)"),
                {**values, "system": system_id, "master": master_id, "status": status},
            )
        return values["id"]

    async def create_race(self, owner_id: UUID, system_id: UUID, *, name: str | None = None) -> UUID:
        values = {
            "id": uuid4(),
            "system": system_id,
            "owner": owner_id,
            "name": name or f"Раса {uuid4().hex[:12]}",
            "slug": f"race-{uuid4().hex}",
        }
        async with self.sessions.begin() as session:
            await session.execute(
                text("INSERT INTO races (id, system_id, owner_id, name, slug, is_homebrew, is_active) "
                     "VALUES (:id, :system, :owner, :name, :slug, false, true)"),
                values,
            )
        return values["id"]

    async def create_character(self, user_id: UUID, *, race_id: UUID | None = None) -> UUID:
        values = {"id": uuid4(), "user": user_id, "name": f"Персонаж {uuid4().hex[:12]}", "race": race_id}
        async with self.sessions.begin() as session:
            await session.execute(
                text("INSERT INTO characters (id, user_id, name, race_id) "
                     "VALUES (:id, :user, :name, :race)"),
                values,
            )
        return values["id"]

    async def grant_access(self, system_id: UUID, user_id: UUID, role: str = "editor",
                           granted_by: UUID | None = None) -> None:
        async with self.sessions.begin() as session:
            session.add(GameSystemAccessGrant(
                system_id=system_id, user_id=user_id, role=role, granted_by=granted_by,
            ))

    async def row(self, table, row_id: UUID):
        async with self.sessions() as session:
            return (await session.execute(select(table).where(table.c.id == row_id))).first()

    async def row_sql(self, sql_table, row_id: UUID):
        async with self.sessions() as session:
            return (await session.execute(
                text(f"SELECT id, owner_id FROM {sql_table} WHERE id = :id"), {"id": row_id}
            )).first()

    async def deactivate(self, user_id: UUID) -> bool:
        """Вызвать деактивацию в отдельной сессии и обязательно закрыть её."""
        async with self.sessions() as session:
            return await soft_delete_user(session, user_id)

    async def hard_delete(self, user_id: UUID) -> None:
        async with self.sessions() as session:
            await hard_delete_user(session, user_id)

    # ─── повторный запуск ───────────────────────────

    async def test_second_deactivation_changes_nothing(self):
        """Вторая деактивация отклоняется: ``deleted_at`` не сдвигается."""
        user_id = await self.create_user()

        self.assertTrue(await self.deactivate(user_id))

        async with self.sessions() as session:
            first = await session.execute(select(USERS.c.deleted_at, USERS.c.updated_at).where(USERS.c.id == user_id))
            stamps = first.one()

        # Повторная операция: идемпотентность реализована через отказ.
        self.assertFalse(await self.deactivate(user_id))

        async with self.sessions() as session:
            after = await session.execute(select(USERS.c.deleted_at, USERS.c.updated_at, USERS.c.is_active).where(
                USERS.c.id == user_id))
            row = after.one()

        self.assertEqual(row.deleted_at, stamps.deleted_at)
        self.assertEqual(row.updated_at, stamps.updated_at)
        self.assertFalse(row.is_active)

    async def test_hard_delete_repeated_is_silent(self):
        """Повторное безвозвратное удаление не падает и ничего не меняет."""
        user_id = await self.create_user()

        await self.hard_delete(user_id)
        self.assertIsNone(await self.row(USERS, user_id))

        await self.hard_delete(user_id)
        self.assertIsNone(await self.row(USERS, user_id))

    # ─── связи владельца ────────────────────────────

    async def test_hard_delete_does_not_transfer_system(self):
        """Использованная система архивируется без передачи; делегирование остаётся.

        Система с игрой — использованная зависимость: карточка архивируется
        (``is_active = False``), но не удаляется и не передаётся другому лицу.
        Кампания владельца архивируется и не стирается каскадом. Делегированные
        права привязаны к своему пользователю (``ondelete CASCADE`` по
        ``user_id``), поэтому удаление владельца их не снимает и не превращает
        редактора во владельца; ``granted_by`` фиксируется как отсутствующее.
        """
        owner_id = await self.create_user()
        editor_id = await self.create_user()
        system_id = await self.create_system(owner_id)
        game_id = await self.create_game(owner_id, system_id)
        await self.grant_access(system_id, editor_id, granted_by=owner_id)

        await self.hard_delete(owner_id)

        system = await self.row(SYSTEMS, system_id)
        self.assertIsNotNone(system)
        self.assertIsNone(system.owner_id)
        self.assertFalse(system.is_active)
        self.assertEqual(system.visibility_scope, "private")

        game = await self.row(GAMES, game_id)
        self.assertIsNotNone(game)
        self.assertEqual(game.status, "archived")
        self.assertIsNone(game.master_id)

        async with self.sessions() as session:
            grants = (await session.execute(
                select(GRANTS.c.user_id, GRANTS.c.role, GRANTS.c.granted_by).where(
                    GRANTS.c.system_id == system_id))).all()

        self.assertEqual(len(grants), 1)
        self.assertEqual(grants[0].user_id, editor_id)
        self.assertEqual(grants[0].role, "editor")
        self.assertIsNone(grants[0].granted_by)

    async def test_hard_delete_removes_unpublished_development(self):
        """Неопубликованная разработка без внешних ссылок удаляется (ТЗ §9)."""
        owner_id = await self.create_user()
        system_id = await self.create_system(owner_id)

        await self.hard_delete(owner_id)

        self.assertIsNone(await self.row(SYSTEMS, system_id))

    async def test_hard_delete_archives_system_with_derivative(self):
        """Система со связанной производной архивируется: RESTRICT-ссылка запрещает удаление."""
        owner_id = await self.create_user()
        other_id = await self.create_user()
        system_id = await self.create_system(owner_id)
        derived_id = await self.create_system(other_id, origin_system_id=system_id)

        await self.hard_delete(owner_id)

        system = await self.row(SYSTEMS, system_id)
        self.assertIsNotNone(system)
        self.assertFalse(system.is_active)
        self.assertIsNone(system.owner_id)
        self.assertIsNotNone(await self.row(SYSTEMS, derived_id))

    # ─── личная библиотека каталога ────────────────

    async def test_hard_delete_removes_unused_catalog_entry(self):
        """Неиспользуемая запись личной библиотеки владельца удаляется (ТЗ §9)."""
        owner_id = await self.create_user()
        system_id = await self.create_system(owner_id)
        race_id = await self.create_race(owner_id, system_id)

        await self.hard_delete(owner_id)

        self.assertIsNone(await self.row_sql(RACES, race_id))

    async def test_hard_delete_archives_used_catalog_entry(self):
        """Используемая запись библиотеки архивируется, а не удаляется.

        Раса, на которую ссылается персонаж, — использованная зависимость:
        запись остаётся, но теряет владельца (``owner_id`` → NULL), как
        «использованная зависимость сохраняется в архиве».
        """
        owner_id = await self.create_user()
        user_id = await self.create_user()
        system_id = await self.create_system(owner_id)
        race_id = await self.create_race(owner_id, system_id)
        await self.create_character(user_id, race_id=race_id)

        await self.hard_delete(owner_id)

        race = await self.row_sql(RACES, race_id)
        self.assertIsNotNone(race)
        self.assertIsNone(race.owner_id)

    async def test_deactivation_keeps_previous_visibility(self):
        """Деактивация владельца не расширяет видимость системы (прежняя остаётся)."""
        owner_id = await self.create_user()
        system_id = await self.create_system(owner_id, visibility="private")

        await self.deactivate(owner_id)

        system = await self.row(SYSTEMS, system_id)
        self.assertIsNotNone(system)
        self.assertEqual(system.visibility_scope, "private")
        self.assertEqual(system.owner_id, owner_id)

    # ─── самостоятельное удаление ───────────────────

    async def test_self_deletion_with_wrong_password_keeps_account(self):
        """Неверный текущий пароль отклоняется, аккаунт остаётся активным."""
        user_id = await self.create_user()
        async with self.sessions.begin() as session:
            await session.execute(text("UPDATE users SET active_session_token = :sid WHERE id = :id"),
                                  {"sid": SESSION_TOKEN, "id": user_id})

        async with self.sessions() as session:
            user = await get_user_by_id(session, user_id)
            with self.assertRaises(CurrentPasswordInvalid):
                await delete_current_account(session, user, "WrongPassw0rd", permanent=True)

        async with self.sessions() as session:
            row = (await session.execute(
                select(USERS.c.is_active, USERS.c.deleted_at).where(USERS.c.id == user_id))).one()

        self.assertTrue(row.is_active)
        self.assertIsNone(row.deleted_at)

    async def test_self_deletion_requires_active_session(self):
        """Удаление без действующей сессии невозможно (защита от чужого вызова)."""
        user_id = await self.create_user()

        async with self.sessions() as session:
            user = await get_user_by_id(session, user_id)
            with self.assertRaises(ProfileSessionExpired):
                await delete_current_account(session, user, PASSWORD, permanent=True)

        self.assertIsNotNone(await self.row(USERS, user_id))
