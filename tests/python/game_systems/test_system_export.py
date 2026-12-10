# tests/python/game_systems/test_system_export.py

"""Экспорт игровой системы в структурированный пакет (ПР-29, ТЗ §8).

ТЗ: «Собственные … системы … экспортируются в структурированный пакет
с версией формата … в пределах прав. … Пакет не раскрывает закрытое».

Сценарии:
* владелец получает пакет с форматом, карточкой, публикациями, комплектом
  и собранным документом;
* редактор получает пакет (право ``export`` в матрице ролей);
* наблюдатель и посторонний пакет не получают;
* публичная карточка сама по себе права экспорта не даёт;
* система без публикаций экспортирует карточку с пустыми разделами;
* архивированная система остаётся экспортируемой владельцем;
* чужой закрытый адрес не раскрывает существование системы.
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
from backend.app.modules.game_systems import errors
from backend.app.modules.game_systems.models.access import GameSystemAccessGrant
from backend.app.modules.game_systems.models.game_systems import GameSystem
from backend.app.modules.game_systems.models.system_versions import (
    GameSystemMechanicVersion,
    GameSystemTextVersion,
    GameSystemVersion,
)
from backend.app.modules.game_systems.services import export_service
from backend.app.modules.users.models.user import User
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
GRANTS = GameSystemAccessGrant.__table__
TEXT_VERSIONS = GameSystemTextVersion.__table__
MECHANIC_VERSIONS = GameSystemMechanicVersion.__table__
SYSTEM_VERSIONS = GameSystemVersion.__table__

MECHANIC = {
    "schema_version": 1,
    "calculations": {"attributes": {}, "derived": {}},
    "initial_attributes": {},
    "resources": {},
}
TEXT_JSON = {"schema_version": 1, "chapters": []}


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


class SystemExportPostgreSQLTests(PostgresTestCase):
    """Экспорт: право EXPORT, состав пакета и закрытость."""

    async def asyncSetUp(self):
        url = database_url()
        await require_connection(url)

        self.schema = f"wl_export_{uuid4().hex}"
        self.owner_id = uuid4()
        self.editor_id = uuid4()
        self.viewer_id = uuid4()
        self.stranger_id = uuid4()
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

            for identifier in (self.owner_id, self.editor_id, self.viewer_id, self.stranger_id):
                await connection.execute(USER_INSERT_SQL, user_values(identifier))

            values = system_values(system_id=self.system_id)
            await connection.execute(
                insert(SYSTEMS).values(
                    id=values["id"],
                    name=values["name"],
                    slug=values["slug"],
                    description="Система для проверки экспорта",
                    rules_engine_version="1.0",
                    owner_id=self.owner_id,
                    visibility_scope="private",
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

    async def export(self, actor_id, system_id=None):
        async with self.sessions.begin() as session:
            user = None if actor_id is None else await session.get(User, actor_id)
            return await export_service.export_system(session, system_id or self.system_id, user)

    async def grant(self, user_id, role):
        async with self.sessions.begin() as session:
            await session.execute(
                insert(GRANTS).values(
                    id=uuid4(),
                    system_id=self.system_id,
                    user_id=user_id,
                    role=role,
                    granted_by=self.owner_id,
                    is_active=True,
                )
            )

    async def publish_bundle(self, *, with_text=True):
        """Опубликовать комплект: механика, текст и привязка current_version."""
        mechanic_id = uuid4()
        text_id = uuid4()
        version_id = uuid4()

        async with self.sessions.begin() as session:
            await session.execute(
                insert(MECHANIC_VERSIONS).values(
                    id=mechanic_id,
                    system_id=self.system_id,
                    version_number=1,
                    source_draft_revision=1,
                    mechanic_json=MECHANIC,
                    rules_engine_version="1.0",
                )
            )
            if with_text:
                await session.execute(
                    insert(TEXT_VERSIONS).values(
                        id=text_id,
                        system_id=self.system_id,
                        version_number=1,
                        source_draft_revision=1,
                        text_json=TEXT_JSON,
                    )
                )
            await session.execute(
                insert(SYSTEM_VERSIONS).values(
                    id=version_id,
                    system_id=self.system_id,
                    version_number=1,
                    text_version_id=text_id if with_text else None,
                    mechanic_version_id=mechanic_id,
                )
            )
            await session.execute(
                update(SYSTEMS)
                .where(SYSTEMS.c.id == self.system_id)
                .values(current_version_id=version_id)
            )

        return {"version_id": version_id, "mechanic_id": mechanic_id, "text_id": text_id if with_text else None}

    # ---------- право экспорта ----------

    async def test_owner_gets_package(self):
        """Владелец получает пакет с версией формата и карточкой системы."""
        package = await self.export(self.owner_id)

        self.assertEqual(package["format"], export_service.EXPORT_FORMAT)
        self.assertEqual(package["format_version"], export_service.EXPORT_FORMAT_VERSION)
        self.assertEqual(package["system"]["id"], str(self.system_id))
        self.assertEqual(package["system"]["owner_id"], str(self.owner_id))
        self.assertEqual(package["system"]["visibility_scope"], "private")
        self.assertIsNotNone(package["exported_at"])

    async def test_editor_gets_package(self):
        """Редактор экспортирует систему: право EXPORT входит в его роль."""
        await self.grant(self.editor_id, "editor")

        package = await self.export(self.editor_id)

        self.assertEqual(package["system"]["id"], str(self.system_id))

    async def test_viewer_denied(self):
        """Наблюдатель не экспортирует: у роли нет права EXPORT."""
        await self.grant(self.viewer_id, "viewer")

        with self.assertRaises(errors.GameSystemAccessDenied):
            await self.export(self.viewer_id)

    async def test_stranger_denied(self):
        """Посторонний не получает даже признака существования закрытой системы."""
        with self.assertRaises(errors.GameSystemNotFound):
            await self.export(self.stranger_id)

    async def test_anonymous_denied(self):
        """Анонимный актор не экспортирует."""
        with self.assertRaises(errors.GameSystemNotFound):
            await self.export(None)

    async def test_public_card_does_not_grant_export(self):
        """Публичная карточка даёт просмотр, но не экспорт."""
        async with self.sessions.begin() as session:
            await session.execute(
                update(SYSTEMS)
                .where(SYSTEMS.c.id == self.system_id)
                .values(visibility_scope="public")
            )

        with self.assertRaises(errors.GameSystemAccessDenied):
            await self.export(self.stranger_id)

    # ---------- состав пакета ----------

    async def test_empty_system_has_empty_sections(self):
        """Без публикаций пакет содержит карточку и пустые разделы."""
        package = await self.export(self.owner_id)

        self.assertIsNone(package["latest_publications"]["text"])
        self.assertIsNone(package["latest_publications"]["mechanic"])
        self.assertIsNone(package["current_version"])
        self.assertIsNone(package["document"])

    async def test_bundle_and_document_exported(self):
        """Комплект и собранный документ попадают в пакет."""
        published = await self.publish_bundle()

        package = await self.export(self.owner_id)

        self.assertEqual(package["latest_publications"]["mechanic"]["id"], str(published["mechanic_id"]))
        self.assertEqual(package["latest_publications"]["text"]["id"], str(published["text_id"]))
        self.assertEqual(package["current_version"]["id"], str(published["version_id"]))
        self.assertEqual(package["current_version"]["mechanic_version_id"], str(published["mechanic_id"]))
        self.assertIsNotNone(package["document"])
        self.assertEqual(package["document"]["rules_engine_version"], "1.0")
        self.assertIn("rules", package["document"])

    async def test_mechanic_only_bundle_exported(self):
        """Комплект без текста экспортируется: текстовая книга необязательна."""
        published = await self.publish_bundle(with_text=False)

        package = await self.export(self.owner_id)

        self.assertIsNone(package["latest_publications"]["text"])
        self.assertEqual(package["current_version"]["id"], str(published["version_id"]))
        self.assertIsNone(package["current_version"]["text_version_id"])
        self.assertIsNotNone(package["document"])

    async def test_latest_publication_is_newest(self):
        """В разделе публикаций берётся последняя по номеру версия."""
        async with self.sessions.begin() as session:
            for number in (1, 2):
                await session.execute(
                    insert(MECHANIC_VERSIONS).values(
                        id=uuid4(),
                        system_id=self.system_id,
                        version_number=number,
                        source_draft_revision=number,
                        mechanic_json=MECHANIC,
                        rules_engine_version="1.0",
                    )
                )

        package = await self.export(self.owner_id)

        self.assertEqual(package["latest_publications"]["mechanic"]["version_number"], 2)

    async def test_archived_system_exported_by_owner(self):
        """Архивная система остаётся экспортируемой владельцем."""
        async with self.sessions.begin() as session:
            await session.execute(
                update(SYSTEMS)
                .where(SYSTEMS.c.id == self.system_id)
                .values(is_active=False)
            )

        package = await self.export(self.owner_id)

        self.assertFalse(package["system"]["is_active"])

    async def test_archived_system_hidden_from_stranger(self):
        """Архивная закрытая система не раскрывается постороннему."""
        async with self.sessions.begin() as session:
            await session.execute(
                update(SYSTEMS)
                .where(SYSTEMS.c.id == self.system_id)
                .values(is_active=False)
            )

        with self.assertRaises(errors.GameSystemNotFound):
            await self.export(self.stranger_id)

    async def test_export_does_not_change_state(self):
        """Экспорт только читает: карточка и комплект не меняются."""
        published = await self.publish_bundle()

        await self.export(self.owner_id)

        async with self.sessions() as session:
            row = (
                await session.execute(
                    select(SYSTEMS.c.current_version_id, SYSTEMS.c.updated_at)
                    .where(SYSTEMS.c.id == self.system_id)
                )
            ).one()
            self.assertEqual(row[0], published["version_id"])


if __name__ == "__main__":
    unittest.main()
