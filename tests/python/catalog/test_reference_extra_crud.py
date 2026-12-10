# tests/python/catalog/test_reference_extra_crud.py

"""Интеграционные тесты generic CRUD «остальных» справочников.

Проверяют на PostgreSQL: видимость записей (публичные + свои), запрет правки
чужой записи, мягкое удаление, мастер системы видит и правит всё в своей
системе, а виды без возможности создания отвечают конфликтом.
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

from backend.app.modules.catalog.errors import CatalogConflict, CatalogNotFound
from backend.app.modules.catalog.models.worldbuilding import Language
from backend.app.modules.catalog.reference_extra_registry import REFERENCE_KINDS
from backend.app.modules.catalog.reference_extra_schemas import (
    BackgroundCreate,
    CreatureCreate,
    LanguageCreate,
    LanguageUpdate,
)
from backend.app.modules.catalog.reference_extra_service import (
    create_item,
    delete_item,
    get_item,
    list_items,
    update_item,
)
from backend.app.modules.game_systems.models.game_systems import GameSystem
from tests.python.rules.pg_support import (
    USER_INSERT_SQL,
    PostgresTestCase,
    apply_migrations,
    require_connection,
    system_values,
    user_values,
)


_GAME_SYSTEMS = GameSystem.__table__
_LANGUAGES = Language.__table__


class ReferenceExtraCrudTests(PostgresTestCase):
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

        self.schema = f"wl_refx_{uuid4().hex}"
        self.owner_id = uuid4()
        self.other_id = uuid4()
        self.system_id = uuid4()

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
            await connection.execute(USER_INSERT_SQL, user_values(self.owner_id))
            await connection.execute(USER_INSERT_SQL, user_values(self.other_id))
            await connection.execute(insert(_GAME_SYSTEMS).values(system_values(self.system_id)))

    async def cleanup_database(self):
        if self.engine is not None:
            await self.engine.dispose()

        try:
            async with self.admin_engine.begin() as connection:
                await connection.execute(text(f'DROP SCHEMA IF EXISTS "{self.schema}" CASCADE'))
        finally:
            await self.admin_engine.dispose()

    async def _create_language(self, owner_id, *, visibility_scope="private"):
        async with self.sessions() as session:
            language = await create_item(
                session,
                REFERENCE_KINDS["languages"],
                self.system_id,
                owner_id,
                LanguageCreate(
                    name=f"Язык {uuid4().hex[:8]}",
                    slug=f"lang-{uuid4().hex}",
                    visibility_scope=visibility_scope,
                ),
            )
            await session.commit()
            return language.id

    # ------------------------------------------------------------------ #

    async def test_create_and_list(self):
        language_id = await self._create_language(self.owner_id)

        async with self.sessions() as session:
            items = await list_items(
                session, REFERENCE_KINDS["languages"], self.system_id, self.owner_id
            )

        self.assertEqual([item.id for item in items], [language_id])

    async def test_public_visible_to_other(self):
        language_id = await self._create_language(self.owner_id, visibility_scope="public")

        async with self.sessions() as session:
            items = await list_items(
                session, REFERENCE_KINDS["languages"], self.system_id, self.other_id
            )

        self.assertEqual([item.id for item in items], [language_id])

    async def test_private_hidden_from_other(self):
        await self._create_language(self.owner_id)

        async with self.sessions() as session:
            items = await list_items(
                session, REFERENCE_KINDS["languages"], self.system_id, self.other_id
            )

        self.assertEqual(items, [])

    async def test_other_cannot_update(self):
        language_id = await self._create_language(self.owner_id)

        async with self.sessions() as session:
            with self.assertRaises(CatalogConflict):
                await update_item(
                    session,
                    REFERENCE_KINDS["languages"],
                    language_id,
                    self.system_id,
                    self.other_id,
                    LanguageUpdate(name="Чужое имя"),
                )

    async def test_other_cannot_delete(self):
        language_id = await self._create_language(self.owner_id)

        async with self.sessions() as session:
            with self.assertRaises(CatalogConflict):
                await delete_item(
                    session,
                    REFERENCE_KINDS["languages"],
                    language_id,
                    self.system_id,
                    self.other_id,
                )

    async def test_update_changes_fields(self):
        language_id = await self._create_language(self.owner_id)

        async with self.sessions() as session:
            updated = await update_item(
                session,
                REFERENCE_KINDS["languages"],
                language_id,
                self.system_id,
                self.owner_id,
                LanguageUpdate(name="Обновлённый", visibility_scope="public"),
            )
            await session.commit()

            self.assertEqual(updated.name, "Обновлённый")
            self.assertEqual(updated.visibility_scope, "public")

    async def test_delete_is_soft(self):
        language_id = await self._create_language(self.owner_id)

        async with self.sessions() as session:
            await delete_item(
                session,
                REFERENCE_KINDS["languages"],
                language_id,
                self.system_id,
                self.owner_id,
            )
            await session.commit()

            items = await list_items(
                session, REFERENCE_KINDS["languages"], self.system_id, self.owner_id
            )

        self.assertEqual(items, [])

        async with self.sessions() as session:
            row = (
                await session.execute(
                    select(_LANGUAGES.c.is_active).where(_LANGUAGES.c.id == language_id)
                )
            ).scalar_one()

        self.assertFalse(row)

    async def test_master_sees_private_of_others(self):
        language_id = await self._create_language(self.owner_id)

        async with self.engine.begin() as connection:
            await connection.execute(
                update(_GAME_SYSTEMS)
                .where(_GAME_SYSTEMS.c.id == self.system_id)
                .values(owner_id=self.other_id)
            )

        async with self.sessions() as session:
            items = await list_items(
                session, REFERENCE_KINDS["languages"], self.system_id, self.other_id
            )

        self.assertEqual([item.id for item in items], [language_id])

    async def test_master_can_update_foreign_record(self):
        language_id = await self._create_language(self.owner_id)

        async with self.engine.begin() as connection:
            await connection.execute(
                update(_GAME_SYSTEMS)
                .where(_GAME_SYSTEMS.c.id == self.system_id)
                .values(owner_id=self.other_id)
            )

        async with self.sessions() as session:
            updated = await update_item(
                session,
                REFERENCE_KINDS["languages"],
                language_id,
                self.system_id,
                self.other_id,
                LanguageUpdate(name="Правка мастера"),
            )
            await session.commit()

        self.assertEqual(updated.name, "Правка мастера")

    async def test_unknown_system_is_not_found(self):
        async with self.sessions() as session:
            with self.assertRaises(CatalogNotFound):
                await list_items(
                    session, REFERENCE_KINDS["languages"], uuid4(), self.owner_id
                )

    async def test_missing_item_is_not_found(self):
        async with self.sessions() as session:
            with self.assertRaises(CatalogNotFound):
                await get_item(
                    session,
                    REFERENCE_KINDS["languages"],
                    uuid4(),
                    self.system_id,
                    self.owner_id,
                )

    async def test_non_writable_kind_rejects_create(self):
        async with self.sessions() as session:
            with self.assertRaises(CatalogConflict):
                await create_item(
                    session,
                    REFERENCE_KINDS["creatures"],
                    self.system_id,
                    self.owner_id,
                    CreatureCreate(
                        name="Гоблин",
                        slug=f"goblin-{uuid4().hex}",
                        size_id=1,
                        type_id=uuid4(),
                    ),
                )

    async def test_fields_absent_on_model_are_ignored(self):
        """У языка нет description — общая база не должна ломать вставку."""

        async with self.sessions() as session:
            language = await create_item(
                session,
                REFERENCE_KINDS["languages"],
                self.system_id,
                self.owner_id,
                LanguageCreate(
                    name="Гномий",
                    slug=f"dwarvish-{uuid4().hex}",
                    description="Описание, которого нет в таблице",
                ),
            )
            await session.commit()

        self.assertEqual(language.name, "Гномий")

    async def test_background_specific_fields(self):
        async with self.sessions() as session:
            background = await create_item(
                session,
                REFERENCE_KINDS["backgrounds"],
                self.system_id,
                self.owner_id,
                BackgroundCreate(
                    name="Моряк",
                    slug=f"sailor-{uuid4().hex}",
                    skill_proficiencies=["athletics", "perception"],
                    feature_name="Бывалый моряк",
                ),
            )
            await session.commit()

        self.assertEqual(background.skill_proficiencies, ["athletics", "perception"])
        self.assertEqual(background.feature_name, "Бывалый моряк")
