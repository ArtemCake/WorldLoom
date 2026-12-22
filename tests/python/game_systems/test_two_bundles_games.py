# tests/python/game_systems/test_two_bundles_games.py

"""ПР-46: две игры на двух комплектах одной книги (прямой тест).

ТЗ (§27-G, приёмка ПР-46): «Выпустить два комплекта с разными публикациями
одной книги, открыть игры на обоих. Обновление источника не меняет прежнюю
игру; опубликованное чтение соответствует закреплённому комплекту».

Тест строится на реальных путях: публикация через
``editor_service.publish_rules_version`` (черновик → комплект с текстом и
механикой) и создание игры через ``lobby_service.create_game`` (игра
привязывается к выпуску механики). Одна книга публикуется дважды, каждая
игра закреплена за своим комплектом; обновление источника и третья
публикация не перепривязывают ни одну из игр, а чтение каждой игры — это
чтение её собственного комплекта.
"""

from __future__ import annotations

import os
import unittest
from uuid import uuid4

from sqlalchemy import select, text
from sqlalchemy.engine import make_url
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.pool import NullPool

from backend.app.infrastructure.database.model_registry import configure_models

# Полная загрузка моделей разрешает строковые ссылки relationship
# ("User", "Game", ...) до первого обращения к мапперам.
configure_models()

from backend.app.modules.game_systems.models.system_versions import GameSystemVersion
from backend.app.modules.game_systems.schemas.game_rules import (
    GameSystemRulesDraftCreate,
    GameSystemRulesDraftUpdate,
    GameSystemRulesPublish,
    RulesProfile,
)
from backend.app.modules.game_systems.services import editor_service
from backend.app.modules.games.models.lobby import Game
from backend.app.modules.games.schemas.lobby import GameCreate
from backend.app.modules.games.services import check_service, lobby_service
from tests.python.rules.pg_support import (
    USER_INSERT_SQL,
    PostgresTestCase,
    apply_migrations,
    require_connection,
    system_values,
    user_values,
)


_BUNDLES = GameSystemVersion.__table__
_GAMES = Game.__table__

# Минимальный исполняемый профиль: один исходный показатель strength.
# Числа различаются в публикациях, чтобы игра читала свой снимок.
_BASE = {
    "schema_version": 4,
    "calculations": {
        "attributes": {"strength": {"label": "Сила", "min_value": 0, "max_value": 30}},
        "derived": {},
    },
    "resources": {},
}


def _profile(strength: int, book_text: str) -> dict:
    """Профиль одной книги: текст главы различается в публикациях."""
    return {
        **_BASE,
        "initial_attributes": {"strength": strength},
        "rulebook": {
            "main": {
                "label": "Основная книга",
                "status": "described",
                "fields": {"intro": book_text},
            }
        },
    }


def database_url():
    """Не использовать рабочие настройки и не выводить реквизиты подключения."""
    raw = os.environ.get("WORLDLOOM_RULES_TEST_URL")

    if not raw:
        raise unittest.SkipTest("Не задан WORLDLOOM_RULES_TEST_URL; проверки PostgreSQL не выполнялись")

    try:
        url = make_url(raw)
    except Exception:
        raise RuntimeError("Некорректный формат WORLDLOOM_RULES_TEST_URL") from None

    if url.drivername != "postgresql+asyncpg":
        raise RuntimeError("Для тестов требуется подключение postgresql+asyncpg")

    if not url.database or not url.database.endswith(("_test", "_tests")):
        raise RuntimeError("Имя отдельной тестовой БД должно заканчиваться на _test или _tests")

    return url


# Не давать pytest считать вспомогательную функцию самостоятельным тестом.
database_url.__test__ = False


class TwoBundlesTwoGamesTests(PostgresTestCase):
    """Две игры на двух комплектах одной книги (ПР-46)."""

    async def asyncSetUp(self):
        url = database_url()
        await require_connection(url)

        self.schema = f"wl_2bundles_{uuid4().hex}"
        self.master_id = uuid4()
        self.engine = None
        self.admin_engine = create_async_engine(url, poolclass=NullPool, hide_parameters=True)
        self.addAsyncCleanup(self.cleanup_database)

        async with self.admin_engine.begin() as connection:
            await connection.execute(text(f'CREATE SCHEMA "{self.schema}"'))

        server_settings = {
            "search_path": self.schema,
            "lock_timeout": "5000",
            "statement_timeout": "10000",
        }

        self.engine = create_async_engine(
            url,
            poolclass=NullPool,
            hide_parameters=True,
            isolation_level="READ COMMITTED",
            connect_args={"server_settings": server_settings},
        )
        self.sessions = async_sessionmaker(self.engine, expire_on_commit=False)

        async with self.engine.begin() as connection:
            await connection.run_sync(apply_migrations)
            await connection.execute(USER_INSERT_SQL, user_values(self.master_id))

    async def cleanup_database(self):
        if self.engine is not None:
            await self.engine.dispose()

        try:
            async with self.admin_engine.begin() as connection:
                await connection.execute(text(f'DROP SCHEMA IF EXISTS "{self.schema}" CASCADE'))
        finally:
            await self.admin_engine.dispose()

    # ---------- вспомогательные шаги ----------

    async def new_system(self):
        values = system_values()

        async with self.sessions.begin() as session:
            await session.execute(
                text(
                    "INSERT INTO game_systems (id, name, slug, rules_engine_version, is_active) "
                    "VALUES (:id, :name, :slug, '1.0', true)"
                ),
                values,
            )

        return values["id"]

    async def create_draft(self, system_id, strength: int, book_text: str):
        data = GameSystemRulesDraftCreate(rules=RulesProfile.model_validate(_profile(strength, book_text)))

        async with self.sessions.begin() as session:
            return await editor_service.create_rules_draft(session, system_id, data)

    async def update_draft(self, system_id, strength: int, book_text: str, expected_revision: int):
        data = GameSystemRulesDraftUpdate(
            expected_revision=expected_revision,
            rules=RulesProfile.model_validate(_profile(strength, book_text)),
        )

        async with self.sessions.begin() as session:
            return await editor_service.update_rules_draft(session, system_id, data)

    async def publish(self, system_id, expected_revision: int):
        data = GameSystemRulesPublish(expected_revision=expected_revision)

        async with self.sessions.begin() as session:
            return await editor_service.publish_rules_version(session, system_id, data)

    async def bundle_row(self, bundle_id):
        """Строка комплекта: ссылки на текст и механику публикации."""
        async with self.sessions() as session:
            return dict(
                (
                    await session.execute(
                        select(
                            _BUNDLES.c.id,
                            _BUNDLES.c.version_number,
                            _BUNDLES.c.text_version_id,
                            _BUNDLES.c.mechanic_version_id,
                        ).where(_BUNDLES.c.id == bundle_id)
                    )
                )
                .mappings()
                .one()
            )

    async def create_game(self, system_id, title: str, rules_version_id):
        data = GameCreate(system_id=system_id, rules_version_id=rules_version_id, title=title)

        async with self.sessions.begin() as session:
            game = await lobby_service.create_game(session, self.master_id, data)
            return game.id

    async def bundle_for_mechanic(self, mechanic_version_id):
        """Комплект, в который закреплён выпуск механики игры."""
        async with self.sessions() as session:
            return dict(
                (
                    await session.execute(
                        select(_BUNDLES.c.id, _BUNDLES.c.text_version_id).where(
                            _BUNDLES.c.mechanic_version_id == mechanic_version_id
                        )
                    )
                )
                .mappings()
                .one()
            )

    async def game_row(self, game_id):
        async with self.sessions() as session:
            return dict(
                (
                    await session.execute(select(_GAMES).where(_GAMES.c.id == game_id))
                )
                .mappings()
                .one()
            )

    async def publish_two_bundles(self):
        """Одна книга, две публикации: первая и вторая редакция."""
        system_id = await self.new_system()

        await self.create_draft(system_id, 10, "Первая редакция книги")
        first = await self.publish(system_id, 1)
        first_row = await self.bundle_row(first.id)

        await self.update_draft(system_id, 18, "Вторая редакция книги", expected_revision=2)
        second = await self.publish(system_id, 3)
        second_row = await self.bundle_row(second.id)

        return system_id, first, first_row, second, second_row

    # ---------- ПР-46: игры на двух комплектах одной книги ----------

    async def test_two_games_read_own_bundle(self):
        """Игра читает свой комплект: свой снимок механики и своё чтение книги."""
        system_id, first, first_row, second, second_row = await self.publish_two_bundles()

        # Публикации одной книги различаются и текстом, и механикой.
        self.assertEqual(first.version_number, 1)
        self.assertEqual(second.version_number, 2)
        self.assertNotEqual(first_row["text_version_id"], second_row["text_version_id"])
        self.assertNotEqual(first_row["mechanic_version_id"], second_row["mechanic_version_id"])

        game_a = await self.create_game(
            system_id, "Игра на первом комплекте", first_row["mechanic_version_id"]
        )
        game_b = await self.create_game(
            system_id, "Игра на втором комплекте", second_row["mechanic_version_id"]
        )

        stored_a = await self.game_row(game_a)
        stored_b = await self.game_row(game_b)
        self.assertEqual(stored_a["rules_version_id"], first_row["mechanic_version_id"])
        self.assertEqual(stored_b["rules_version_id"], second_row["mechanic_version_id"])

        # Каждая игра читает свой числовой снимок — реальный путь броска.
        async with self.sessions() as session:
            profile_a = await check_service._load_profile(session, stored_a["rules_version_id"])
            profile_b = await check_service._load_profile(session, stored_b["rules_version_id"])

        self.assertEqual(profile_a.initial_attributes["strength"], 10)
        self.assertEqual(profile_b.initial_attributes["strength"], 18)

        # Выпуск механики игры закреплён ровно за одним комплектом.
        bundle_a = await self.bundle_for_mechanic(stored_a["rules_version_id"])
        bundle_b = await self.bundle_for_mechanic(stored_b["rules_version_id"])
        self.assertEqual(bundle_a["id"], first.id)
        self.assertEqual(bundle_b["id"], second.id)

        # Опубликованное чтение соответствует закреплённому комплекту.
        async with self.sessions() as session:
            read_a = await editor_service.get_rules_version(session, system_id, bundle_a["id"])
            read_b = await editor_service.get_rules_version(session, system_id, bundle_b["id"])

        self.assertEqual(read_a.rules.rulebook["main"].fields["intro"], "Первая редакция книги")
        self.assertEqual(read_b.rules.rulebook["main"].fields["intro"], "Вторая редакция книги")

    async def test_source_update_and_third_release_keep_games(self):
        """Обновление источника и третья публикация не меняют прежние игры."""
        system_id, first, first_row, second, second_row = await self.publish_two_bundles()

        game_a = await self.create_game(
            system_id, "Игра на первом комплекте", first_row["mechanic_version_id"]
        )
        game_b = await self.create_game(
            system_id, "Игра на втором комплекте", second_row["mechanic_version_id"]
        )

        # Обновление источника без публикации: игры не перепривязываются.
        await self.update_draft(system_id, 25, "Третья редакция книги", expected_revision=4)

        stored_a = await self.game_row(game_a)
        stored_b = await self.game_row(game_b)
        self.assertEqual(stored_a["rules_version_id"], first_row["mechanic_version_id"])
        self.assertEqual(stored_b["rules_version_id"], second_row["mechanic_version_id"])

        # Третья публикация: система идёт вперёд, прежние игры остаются.
        third = await self.publish(system_id, 5)
        third_row = await self.bundle_row(third.id)
        self.assertEqual(third.version_number, 3)

        stored_a = await self.game_row(game_a)
        stored_b = await self.game_row(game_b)
        self.assertEqual(stored_a["rules_version_id"], first_row["mechanic_version_id"])
        self.assertEqual(stored_b["rules_version_id"], second_row["mechanic_version_id"])

        async with self.sessions() as session:
            current = (
                await session.execute(
                    text("SELECT current_version_id FROM game_systems WHERE id = :id"),
                    {"id": system_id},
                )
            ).scalar_one()

        # Текущий комплект системы — третий, а не прежние: игры на нём не стоят.
        self.assertEqual(current, third.id)
        self.assertNotEqual(current, first.id)
        self.assertNotEqual(current, second.id)

        # Чтения прежних комплектов не изменились; чтение третьего — новая редакция.
        async with self.sessions() as session:
            read_a = await editor_service.get_rules_version(session, system_id, first.id)
            read_b = await editor_service.get_rules_version(session, system_id, second.id)
            read_c = await editor_service.get_rules_version(session, system_id, third.id)

        self.assertEqual(read_a.rules.rulebook["main"].fields["intro"], "Первая редакция книги")
        self.assertEqual(read_b.rules.rulebook["main"].fields["intro"], "Вторая редакция книги")
        self.assertEqual(read_c.rules.rulebook["main"].fields["intro"], "Третья редакция книги")

        # Числовые снимки прежних игр прежние.
        async with self.sessions() as session:
            profile_a = await check_service._load_profile(session, first_row["mechanic_version_id"])
            profile_b = await check_service._load_profile(session, second_row["mechanic_version_id"])

        self.assertEqual(profile_a.initial_attributes["strength"], 10)
        self.assertEqual(profile_b.initial_attributes["strength"], 18)


if __name__ == "__main__":
    unittest.main()