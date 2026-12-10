# tests/python/catalog/test_reference_crud.py

"""Интеграционные тесты CRUD справочных данных (Race, CharacterClass, Spell).

Проверяют видимость записей (публичные + собственные), запрет на изменение
чужих записей, мягкое удаление (is_active=False) и привязку к системе.
"""

from __future__ import annotations

import os
import unittest
from uuid import uuid4

from sqlalchemy import insert, select, text
from sqlalchemy.engine import make_url
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.pool import NullPool

from backend.app.infrastructure.database.model_registry import configure_models

configure_models()

from backend.app.modules.catalog.errors import CatalogConflict, CatalogNotFound
from backend.app.modules.catalog.models.character_building import Race, CharacterClass
from backend.app.modules.catalog.models.magic import Spell
from backend.app.modules.catalog.reference_schemas import (
    RaceCreate,
    RaceUpdate,
    CharacterClassCreate,
    CharacterClassUpdate,
    SpellCreate,
    SpellUpdate,
    SubclassCreate,
)
from backend.app.modules.catalog.reference_service import (
    create_race,
    create_character_class,
    create_spell,
    create_subclass,
    delete_race,
    delete_character_class,
    delete_spell,
    delete_subclass,
    get_race,
    get_character_class,
    get_spell,
    list_races,
    list_character_classes,
    list_spells,
    list_subclasses,
    update_race,
    update_character_class,
    update_spell,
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


class ReferenceCrudTests(PostgresTestCase):
    """Тесты сервиса справочных данных."""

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

        self.schema = f"wl_ref_{uuid4().hex}"
        self.owner_id = uuid4()
        self.other_id = uuid4()
        self.system_id = uuid4()
        self.other_system_id = uuid4()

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
            await connection.execute(insert(_GAME_SYSTEMS).values(system_values(self.other_system_id)))

    async def cleanup_database(self):
        if self.engine is not None:
            await self.engine.dispose()

        try:
            async with self.admin_engine.begin() as connection:
                await connection.execute(text(f'DROP SCHEMA IF EXISTS "{self.schema}" CASCADE'))
        finally:
            await self.admin_engine.dispose()

    # ------------------------------------------------------------------ #
    #  Вспомогательные методы
    # ------------------------------------------------------------------ #

    async def _create_race(self, owner_id, *, visibility_scope="private", system_id=None):
        async with self.sessions() as session:
            race = await create_race(
                session,
                system_id or self.system_id,
                owner_id,
                RaceCreate(
                    name=f"Раса {uuid4().hex[:8]}",
                    slug=f"race-{uuid4().hex}",
                    visibility_scope=visibility_scope,
                ),
            )
            await session.commit()
            return race.id

    async def _create_class(self, owner_id, *, visibility_scope="private"):
        async with self.sessions() as session:
            cls = await create_character_class(
                session,
                self.system_id,
                owner_id,
                CharacterClassCreate(
                    name=f"Класс {uuid4().hex[:8]}",
                    slug=f"class-{uuid4().hex}",
                    visibility_scope=visibility_scope,
                ),
            )
            await session.commit()
            return cls.id

    async def _create_spell(self, owner_id, *, visibility_scope="private"):
        async with self.sessions() as session:
            spell = await create_spell(
                session,
                self.system_id,
                owner_id,
                SpellCreate(
                    name=f"Заклинание {uuid4().hex[:8]}",
                    slug=f"spell-{uuid4().hex}",
                    casting_time="1 действие",
                    range="60 футов",
                    duration="Мгновенно",
                    visibility_scope=visibility_scope,
                ),
            )
            await session.commit()
            return spell.id

    # ------------------------------------------------------------------ #
    #  Race
    # ------------------------------------------------------------------ #

    async def test_create_and_list_race(self):
        race_id = await self._create_race(self.owner_id)

        async with self.sessions() as session:
            races = await list_races(session, self.system_id, self.owner_id)

        self.assertEqual([r.id for r in races], [race_id])

    async def test_public_race_visible_to_other(self):
        race_id = await self._create_race(self.owner_id, visibility_scope="public")

        async with self.sessions() as session:
            races = await list_races(session, self.system_id, self.other_id)

        self.assertEqual([r.id for r in races], [race_id])

    async def test_private_race_hidden_from_other(self):
        await self._create_race(self.owner_id)

        async with self.sessions() as session:
            races = await list_races(session, self.system_id, self.other_id)

        self.assertEqual(races, [])

    async def test_private_race_not_found_by_direct_id(self):
        race_id = await self._create_race(self.owner_id)

        async with self.sessions() as session:
            with self.assertRaises(CatalogNotFound):
                await get_race(session, race_id, self.system_id, self.other_id)

    async def test_race_of_other_system_not_listed(self):
        await self._create_race(self.owner_id, visibility_scope="public", system_id=self.other_system_id)

        async with self.sessions() as session:
            races = await list_races(session, self.system_id, self.owner_id)

        self.assertEqual(races, [])

    async def test_update_race_own(self):
        race_id = await self._create_race(self.owner_id)

        async with self.sessions() as session:
            race = await update_race(
                session, race_id, self.system_id, self.owner_id, RaceUpdate(name="Новое имя", speed=35)
            )
            await session.commit()
            self.assertEqual(race.name, "Новое имя")
            self.assertEqual(race.speed, 35)

    async def test_update_foreign_race_rejected(self):
        race_id = await self._create_race(self.owner_id)

        async with self.sessions() as session:
            with self.assertRaises(CatalogConflict):
                await update_race(
                    session, race_id, self.system_id, self.other_id, RaceUpdate(name="Чужое")
                )

    async def test_delete_race_soft(self):
        race_id = await self._create_race(self.owner_id)

        async with self.sessions() as session:
            await delete_race(session, race_id, self.system_id, self.owner_id)
            await session.commit()

        async with self.sessions() as session:
            with self.assertRaises(CatalogNotFound):
                await get_race(session, race_id, self.system_id, self.owner_id)

            row = (
                await session.execute(select(Race.is_active).where(Race.id == race_id))
            ).scalar_one()
            self.assertFalse(row)

    async def test_delete_foreign_race_rejected(self):
        race_id = await self._create_race(self.owner_id)

        async with self.sessions() as session:
            with self.assertRaises(CatalogConflict):
                await delete_race(session, race_id, self.system_id, self.other_id)

    # ------------------------------------------------------------------ #
    #  CharacterClass
    # ------------------------------------------------------------------ #

    async def test_create_and_list_class(self):
        class_id = await self._create_class(self.owner_id)

        async with self.sessions() as session:
            classes = await list_character_classes(session, self.system_id, self.owner_id)

        self.assertEqual([c.id for c in classes], [class_id])

    async def test_private_class_hidden_from_other(self):
        await self._create_class(self.owner_id)

        async with self.sessions() as session:
            classes = await list_character_classes(session, self.system_id, self.other_id)

        self.assertEqual(classes, [])

    async def test_update_foreign_class_rejected(self):
        class_id = await self._create_class(self.owner_id)

        async with self.sessions() as session:
            with self.assertRaises(CatalogConflict):
                await update_character_class(
                    session, class_id, self.system_id, self.other_id, CharacterClassUpdate(hit_die=12)
                )

    async def test_delete_class_soft(self):
        class_id = await self._create_class(self.owner_id)

        async with self.sessions() as session:
            await delete_character_class(session, class_id, self.system_id, self.owner_id)
            await session.commit()

        async with self.sessions() as session:
            with self.assertRaises(CatalogNotFound):
                await get_character_class(session, class_id, self.system_id, self.owner_id)

    # ------------------------------------------------------------------ #
    #  Spell
    # ------------------------------------------------------------------ #

    async def test_create_and_list_spell(self):
        spell_id = await self._create_spell(self.owner_id)

        async with self.sessions() as session:
            spells = await list_spells(session, self.system_id, self.owner_id)

        self.assertEqual([s.id for s in spells], [spell_id])

    async def test_public_spell_visible_to_other(self):
        spell_id = await self._create_spell(self.owner_id, visibility_scope="public")

        async with self.sessions() as session:
            spell = await get_spell(session, spell_id, self.system_id, self.other_id)

        self.assertEqual(spell.id, spell_id)

    async def test_update_spell_own(self):
        spell_id = await self._create_spell(self.owner_id)

        async with self.sessions() as session:
            spell = await update_spell(
                session, spell_id, self.system_id, self.owner_id, SpellUpdate(level=3)
            )
            await session.commit()
            self.assertEqual(spell.level, 3)

    async def test_update_foreign_spell_rejected(self):
        spell_id = await self._create_spell(self.owner_id)

        async with self.sessions() as session:
            with self.assertRaises(CatalogConflict):
                await update_spell(
                    session, spell_id, self.system_id, self.other_id, SpellUpdate(level=1)
                )

    async def test_delete_spell_soft(self):
        spell_id = await self._create_spell(self.owner_id)

        async with self.sessions() as session:
            await delete_spell(session, spell_id, self.system_id, self.owner_id)
            await session.commit()

        async with self.sessions() as session:
            with self.assertRaises(CatalogNotFound):
                await get_spell(session, spell_id, self.system_id, self.owner_id)

    # ------------------------------------------------------------------ #
    #  Subclass
    # ------------------------------------------------------------------ #

    async def _create_subclass(self, owner_id, *, class_id, visibility_scope="private"):
        async with self.sessions() as session:
            subclass = await create_subclass(
                session,
                self.system_id,
                owner_id,
                SubclassCreate(
                    class_id=class_id,
                    name=f"Подкласс {uuid4().hex[:8]}",
                    slug=f"subclass-{uuid4().hex}",
                    visibility_scope=visibility_scope,
                ),
            )
            await session.commit()
            return subclass.id

    async def test_create_and_list_subclass(self):
        class_id = await self._create_class(self.owner_id)
        subclass_id = await self._create_subclass(self.owner_id, class_id=class_id)

        async with self.sessions() as session:
            subclasses = await list_subclasses(session, self.system_id, self.owner_id)

        self.assertEqual([s.id for s in subclasses], [subclass_id])

    async def test_subclass_filtered_by_class(self):
        first_class = await self._create_class(self.owner_id)
        second_class = await self._create_class(self.owner_id)
        await self._create_subclass(self.owner_id, class_id=first_class)
        second_sub = await self._create_subclass(self.owner_id, class_id=second_class)

        async with self.sessions() as session:
            filtered = await list_subclasses(session, self.system_id, self.owner_id, class_id=second_class)

        self.assertEqual([s.id for s in filtered], [second_sub])

    async def test_subclass_requires_accessible_class(self):
        async with self.sessions() as session:
            with self.assertRaises(CatalogNotFound):
                await create_subclass(
                    session,
                    self.system_id,
                    self.owner_id,
                    SubclassCreate(
                        class_id=uuid4(),
                        name="Нет класса",
                        slug=f"sub-{uuid4().hex}",
                    ),
                )

    async def test_private_subclass_hidden_from_other(self):
        class_id = await self._create_class(self.owner_id, visibility_scope="public")
        await self._create_subclass(self.owner_id, class_id=class_id)

        async with self.sessions() as session:
            subclasses = await list_subclasses(session, self.system_id, self.other_id)

        self.assertEqual(subclasses, [])

    async def test_delete_foreign_subclass_rejected(self):
        class_id = await self._create_class(self.owner_id, visibility_scope="public")
        subclass_id = await self._create_subclass(self.owner_id, class_id=class_id, visibility_scope="public")

        async with self.sessions() as session:
            with self.assertRaises(CatalogConflict):
                await delete_subclass(session, subclass_id, self.system_id, self.other_id)


if __name__ == "__main__":
    unittest.main()
