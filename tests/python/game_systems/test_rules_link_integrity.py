# tests/python/game_systems/test_rules_link_integrity.py

"""Закрепление правил за персонажем и игрой защищено на уровне схемы (PostgreSQL).

Публикацию механики нельзя вырвать из-под состояния игры: лист персонажа
(`characters.state_rules_version_id`, `character_sheets.state_rules_version_id`)
и игра (`games` композитным `fk_games_rules_version_same_system`) ссылаются на
`game_system_mechanic_versions` с `ondelete=RESTRICT`. Отчёт v2.0 (раздел 5)
называет это главным ограничением плана удаления: таблицы версий — не
«старый редактор», а источник закреплённых правил.

Разделяют два независимых блока, и тесты проверяют именно их разделение:

- триггер защиты публикации (§27-G) отклоняет DELETE опубликованной версии
  кодом 55000, пока не выставлен служебный параметр worldloom.removing_system_id;
- внешний ключ RESTRICT отклоняет удаление кодом 23001 restrict_violation даже
  когда параметр выставлен, то есть штатное удаление системы не разрывает чужое
  закрепление.

Композитная связь игры дополнительно проверяется на «свою» систему: сослаться на
версию правил другой системы нельзя — вставка отклоняется кодом 23503
foreign_key_violation. Разные коды подтверждают, что блокирует именно RESTRICT
при удалении, а не проверка соответствия при вставке.

Позитивный случай обязателен: после снятия ссылки версия удаляется штатно,
иначе нельзя отличить защиту закрепления от сломанного удаления.
"""

from __future__ import annotations
import os
import unittest
from uuid import uuid4
from sqlalchemy import insert, make_url, select, text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.pool import NullPool

from backend.app.infrastructure.database.model_registry import configure_models

configure_models()

from backend.app.modules.characters.models import Character, CharacterSheet
from backend.app.modules.game_systems.errors import GameSystemDeletionBlocked
from backend.app.modules.game_systems.models.game_systems import GameSystem
from backend.app.modules.game_systems.models.system_versions import (
    GameSystemMechanicVersion,
)
from backend.app.modules.game_systems.services.delete_service import delete_game_system
from backend.app.modules.games.models.lobby import Game
from backend.db_migrations.system_rules_protection import REMOVAL_SETTING
from tests.python.rules.pg_support import (
    USER_INSERT_SQL,
    PostgresTestCase,
    apply_migrations,
    require_connection,
    system_values,
    user_values,
)


_SYSTEMS = GameSystem.__table__
_MECH = GameSystemMechanicVersion.__table__
_CHARACTERS = Character.__table__
_SHEETS = CharacterSheet.__table__
_GAMES = Game.__table__

MECHANIC_SNAPSHOT = {
    "schema_version": 1,
    "calculations": {"attributes": {}, "derived": {}},
    "initial_attributes": {},
    "resources": {},
}

# Удаление строки, на которую ссылается ON DELETE RESTRICT, PostgreSQL
# отклоняет отдельным кодом restrict_violation — не общим foreign_key_violation.
RESTRICT_STATE = "23001"
# Вставка с несовпадающей парой (system_id, rules_version_id) — это уже
# обычное нарушение внешнего ключа.
FOREIGN_KEY_STATE = "23503"
# Код защиты публикации, которую поднимают триггеры db_migrations.
PROTECTION_STATE = "55000"


def database_url():
    raw = os.environ.get("WORLDLOOM_RULES_TEST_URL")

    if not raw:
        raise unittest.SkipTest("Нет WORLDLOOM_RULES_TEST_URL; PostgreSQL-проверки пропущены")

    url = make_url(raw)

    if url.drivername != "postgresql+asyncpg":
        raise RuntimeError("Должен использоваться postgresql+asyncpg")

    if not url.database or not url.database.endswith(("_test", "_tests")):
        raise RuntimeError("Имя базы должно оканчиваться на _test или _tests")

    return url


database_url.__test__ = False


def sqlstate(error: DBAPIError):
    return getattr(error.orig, "sqlstate", None) or getattr(error.orig, "pgcode", None)


class _RulesLinkFixture(PostgresTestCase):
    """Общая схема: система, опубликованная версия, закрепившие её объекты."""

    async def asyncSetUp(self):
        url = database_url()
        await require_connection(url)

        self.schema = f"wl_ruleslink_{uuid4().hex}"
        self.owner_id = uuid4()
        self.system_id = uuid4()
        self.other_system_id = uuid4()
        self.mechanic_id = uuid4()
        self.other_mechanic_id = uuid4()
        self.character_id = uuid4()
        self.game_id = uuid4()
        self.sheet_id = uuid4()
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
            await connection.execute(USER_INSERT_SQL, user_values(self.owner_id))

            for system_id in (self.system_id, self.other_system_id):
                values = system_values(system_id=system_id)
                await connection.execute(
                    insert(_SYSTEMS).values(
                        id=values["id"],
                        name=values["name"],
                        slug=values["slug"],
                        rules_engine_version="1.0",
                        is_active=True,
                    )
                )

            for system_id, mechanic_id in (
                (self.system_id, self.mechanic_id),
                (self.other_system_id, self.other_mechanic_id),
            ):
                await connection.execute(
                    insert(_MECH).values(
                        id=mechanic_id,
                        system_id=system_id,
                        version_number=1,
                        source_draft_revision=1,
                        mechanic_json=MECHANIC_SNAPSHOT,
                        rules_engine_version="1.0",
                    )
                )

            # Персонаж закрепляет опубликованную механику своей системы.
            # CHECK ck_characters_state_shape требует format: {"schema_version": 1, "attributes": {}}
            await connection.execute(
                insert(_CHARACTERS).values(
                    id=self.character_id,
                    user_id=self.owner_id,
                    name="Закреплённый персонаж",
                    state_json={"schema_version": 1, "attributes": {}},
                    state_rules_version_id=self.mechanic_id,
                )
            )

            # Игра привязана к той же версии композитной связью «своя система».
            await connection.execute(
                insert(_GAMES).values(
                    id=self.game_id,
                    system_id=self.system_id,
                    rules_version_id=self.mechanic_id,
                    master_id=self.owner_id,
                    title="Игра с закреплёнными правилами",
                    is_homebrew_allowed=False,
                )
            )

            await connection.execute(
                insert(_SHEETS).values(
                    id=self.sheet_id,
                    player_id=self.owner_id,
                    game_id=self.game_id,
                    is_active_in_game=True,
                    state_json={"schema_version": 1, "attributes": {}},
                    state_rules_version_id=self.mechanic_id,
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

    async def expect_database_error(self, statement, params, expected_state):
        with self.assertRaises(DBAPIError) as caught:
            async with self.sessions.begin() as session:
                await session.execute(text(statement), params)

        self.assertEqual(
            sqlstate(caught.exception),
            expected_state,
            f"Ожидался код {expected_state}, получен {sqlstate(caught.exception)}",
        )

    async def count_rows(self, table, row_id) -> int:
        async with self.sessions() as session:
            result = await session.execute(select(table.c.id).where(table.c.id == row_id))
            return len(result.all())

    async def set_removal_setting(self, session, system_id):
        await session.execute(
            text("SELECT set_config(:setting, CAST(:sid AS text), true)"),
            {"setting": REMOVAL_SETTING, "sid": str(system_id)},
        )


class RulesLinkIntegrityPostgreSQLTests(_RulesLinkFixture):
    """Закреплённые правила переживают попытки удаления версии и системы."""

    # ── Защита публикации блокирует удаление раньше внешнего ключа ──

    async def test_delete_linked_version_rejected_by_publication_trigger(self):
        await self.expect_database_error(
            "DELETE FROM game_system_mechanic_versions WHERE id = :vid",
            {"vid": self.mechanic_id},
            PROTECTION_STATE,
        )

        self.assertEqual(await self.count_rows(_MECH, self.mechanic_id), 1)
        self.assertEqual(await self.count_rows(_CHARACTERS, self.character_id), 1)

    # ── RESTRICT работает и при штатном удалении системы ─────────────

    async def test_removal_setting_does_not_break_character_link(self):
        """Служебный флаг удаления системы не разрывает закрепление листа."""
        async def attempt(session):
            await self.set_removal_setting(session, self.system_id)
            await session.execute(
                text("DELETE FROM game_system_mechanic_versions WHERE id = :vid"),
                {"vid": self.mechanic_id},
            )

        with self.assertRaises(DBAPIError) as caught:
            async with self.sessions.begin() as session:
                await attempt(session)

        self.assertEqual(sqlstate(caught.exception), RESTRICT_STATE)
        self.assertEqual(await self.count_rows(_MECH, self.mechanic_id), 1)

        async with self.sessions() as session:
            stored = await session.execute(
                select(_CHARACTERS.c.state_rules_version_id).where(
                    _CHARACTERS.c.id == self.character_id
                )
            )
            self.assertEqual(stored.scalar_one(), self.mechanic_id)

    async def test_removal_setting_does_not_break_sheet_link(self):
        async def attempt(session):
            await self.set_removal_setting(session, self.system_id)
            await session.execute(
                text("DELETE FROM game_system_mechanic_versions WHERE id = :vid"),
                {"vid": self.mechanic_id},
            )

        with self.assertRaises(DBAPIError) as caught:
            async with self.sessions.begin() as session:
                await attempt(session)

        self.assertEqual(sqlstate(caught.exception), RESTRICT_STATE)
        self.assertEqual(await self.count_rows(_SHEETS, self.sheet_id), 1)

    # ── Композитная связь игры обязана оставаться «своей» ────────────

    async def test_game_cannot_link_version_of_foreign_system(self):
        with self.assertRaises(DBAPIError) as caught:
            async with self.sessions.begin() as session:
                await session.execute(
                    insert(_GAMES).values(
                        id=uuid4(),
                        system_id=self.system_id,
                        rules_version_id=self.other_mechanic_id,
                        master_id=self.owner_id,
                        title="Чужие правила",
                        is_homebrew_allowed=False,
                    )
                )

        self.assertEqual(sqlstate(caught.exception), FOREIGN_KEY_STATE)

        async with self.sessions() as session:
            result = await session.execute(
                select(_GAMES.c.id).where(_GAMES.c.title == "Чужие правила")
            )
            self.assertEqual(result.all(), [])

    async def test_game_cannot_link_missing_version(self):
        with self.assertRaises(DBAPIError) as caught:
            async with self.sessions.begin() as session:
                await session.execute(
                    insert(_GAMES).values(
                        id=uuid4(),
                        system_id=self.system_id,
                        rules_version_id=uuid4(),
                        master_id=self.owner_id,
                        title="Несуществующая версия",
                        is_homebrew_allowed=False,
                    )
                )

        self.assertEqual(sqlstate(caught.exception), FOREIGN_KEY_STATE)

    # ── Удаление системы не обходит закрепления ──────────────────────

    async def test_system_delete_blocked_while_versions_and_links_exist(self):
        await self.expect_database_error(
            "DELETE FROM game_systems WHERE id = :sid",
            {"sid": self.system_id},
            RESTRICT_STATE,
        )

        self.assertEqual(await self.count_rows(_SYSTEMS, self.system_id), 1)
        self.assertEqual(await self.count_rows(_MECH, self.mechanic_id), 1)
        self.assertEqual(await self.count_rows(_GAMES, self.game_id), 1)
        self.assertEqual(await self.count_rows(_CHARACTERS, self.character_id), 1)

    async def test_system_delete_with_removal_setting_still_blocked_by_links(self):
        """Даже помеченное удаление системы упирается в закрепления."""
        async def attempt(session):
            await self.set_removal_setting(session, self.system_id)
            await session.execute(
                text("DELETE FROM game_system_mechanic_versions WHERE id = :vid"),
                {"vid": self.mechanic_id},
            )
            await session.execute(
                text("DELETE FROM game_systems WHERE id = :sid"),
                {"sid": self.system_id},
            )

        with self.assertRaises(DBAPIError) as caught:
            async with self.sessions.begin() as session:
                await attempt(session)

        self.assertEqual(sqlstate(caught.exception), RESTRICT_STATE)
        self.assertEqual(await self.count_rows(_SYSTEMS, self.system_id), 1)
        self.assertEqual(await self.count_rows(_MECH, self.mechanic_id), 1)

    # ── Позитив: блок создаёт именно закрепление ─────────────────────

    async def test_version_removable_after_links_are_released(self):
        # CHECK ck_characters_state_binding требует:
        # (state_json IS NULL AND state_rules_version_id IS NULL)
        # OR (state_json IS NOT NULL AND state_rules_version_id IS NOT NULL)
        async with self.sessions.begin() as session:
            await session.execute(
                text("DELETE FROM character_sheets WHERE id = :id"),
                {"id": self.sheet_id},
            )
            await session.execute(
                text("DELETE FROM games WHERE id = :id"),
                {"id": self.game_id},
            )
            await session.execute(
                text(
                    "UPDATE characters SET state_json = NULL, "
                    "state_rules_version_id = NULL WHERE id = :id"
                ),
                {"id": self.character_id},
            )

        async with self.sessions.begin() as session:
            await self.set_removal_setting(session, self.system_id)
            await session.execute(
                text("DELETE FROM game_system_mechanic_versions WHERE id = :vid"),
                {"vid": self.mechanic_id},
            )

        self.assertEqual(await self.count_rows(_MECH, self.mechanic_id), 0)

        async with self.sessions() as session:
            stored = await session.execute(
                select(_CHARACTERS.c.state_rules_version_id).where(
                    _CHARACTERS.c.id == self.character_id
                )
            )
            self.assertIsNone(stored.scalar_one())


class DeleteServiceAgainstLinksPostgreSQLTests(_RulesLinkFixture):
    """Сервис удаления системы отказывает на закреплении, а не падает в БД.

    Проверка зависимостей читает фактические внешние ключи, но только
    прямые ссылки на таблицу систем. Закрепление правил листом и игрой
    указывает на таблицу версий механики, поэтому такой обзор обязан
    учитывать их явно: иначе удаление доходит до DELETE по версии и
    получает сырую IntegrityError вместо разборчивого отказа.
    """

    async def test_service_refuses_while_character_links_rules(self):
        async with self.sessions() as session:
            with self.assertRaises(GameSystemDeletionBlocked) as caught:
                await delete_game_system(session, self.system_id)

        self.assertTrue(
            any("characters" in blocker for blocker in caught.exception.blockers),
            f"В перечне блокировок нет листа персонажа: {caught.exception.blockers}",
        )

        # Отказ не должен оставить частичных удалений.
        self.assertEqual(await self.count_rows(_MECH, self.mechanic_id), 1)
        self.assertEqual(await self.count_rows(_SYSTEMS, self.system_id), 1)

    async def test_service_refuses_while_game_links_rules(self):
        async def release_character(session):
            await session.execute(
                text("UPDATE characters SET state_json = NULL, "
                     "state_rules_version_id = NULL WHERE id = :id"),
                {"id": self.character_id},
            )

        async with self.sessions.begin() as session:
            await release_character(session)

        async with self.sessions() as session:
            with self.assertRaises(GameSystemDeletionBlocked):
                await delete_game_system(session, self.system_id)

        self.assertEqual(await self.count_rows(_GAMES, self.game_id), 1)
        self.assertEqual(await self.count_rows(_MECH, self.mechanic_id), 1)

    async def test_service_names_character_when_only_character_links_rules(self):
        """Закрепление листа видно сервису и без игры.

        Игра попадает в перечень блокировок «случайно»: её композитный ключ
        (system_id, rules_version_id) не совпадает с простым system_id, и
        проверка считает его необработанным. Лист ссылается на версию
        механики одинарным ключом, поэтому его обязан замечать отдельный
        обзор ссылок на таблицы версий.
        """
        async with self.sessions.begin() as session:
            await session.execute(
                text("DELETE FROM character_sheets WHERE id = :id"),
                {"id": self.sheet_id},
            )
            await session.execute(
                text("DELETE FROM games WHERE id = :id"),
                {"id": self.game_id},
            )

        async with self.sessions() as session:
            with self.assertRaises(GameSystemDeletionBlocked) as caught:
                await delete_game_system(session, self.system_id)

        self.assertTrue(
            any("characters" in blocker for blocker in caught.exception.blockers),
            f"В перечне блокировок нет листа персонажа: {caught.exception.blockers}",
        )

        # Отказ обязан оставить и версию, и систему: частичного удаления нет.
        self.assertEqual(await self.count_rows(_MECH, self.mechanic_id), 1)
        self.assertEqual(await self.count_rows(_SYSTEMS, self.system_id), 1)

    async def test_service_deletes_system_without_links(self):
        """Свободная система удаляется штатно: блок создаёт именно закрепление."""
        async with self.sessions.begin() as session:
            await session.execute(
                text("DELETE FROM character_sheets WHERE id = :id"),
                {"id": self.sheet_id},
            )
            await session.execute(
                text("DELETE FROM games WHERE id = :id"),
                {"id": self.game_id},
            )
            await session.execute(
                text("UPDATE characters SET state_json = NULL, "
                     "state_rules_version_id = NULL WHERE id = :id"),
                {"id": self.character_id},
            )

        async with self.sessions.begin() as session:
            outcome = await delete_game_system(session, self.system_id)

        self.assertTrue(outcome["deleted"])
        self.assertEqual(await self.count_rows(_SYSTEMS, self.system_id), 0)
        self.assertEqual(await self.count_rows(_MECH, self.mechanic_id), 0)
