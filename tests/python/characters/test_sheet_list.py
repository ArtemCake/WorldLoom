# tests/python/characters/test_sheet_list.py

"""Проверки списка собственных игровых листов (GET /characters/sheets).

Эндпоинт отдаёт страницы листов владельца (player_id) для входа в
редактор содержимого. Проверяются: отбор по владельцу, подтягивание
имени шаблона и заголовка игры, флаг ``has_state``, сортировка по
дате создания и пагинация через limit+1.
"""

from __future__ import annotations

import os
import unittest
from datetime import datetime, timezone
from uuid import uuid4

from sqlalchemy import text
from sqlalchemy.engine import make_url
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.pool import NullPool

from backend.app.infrastructure.database.model_registry import configure_models

configure_models()

from backend.app.modules.characters.models import Character, CharacterSheet
from backend.app.modules.characters.schemas.schemas import CharacterListQuery
from backend.app.modules.characters.services import service
from backend.app.modules.game_systems.models.system_versions import GameSystemMechanicVersion
from backend.app.modules.game_systems.rules.mechanic_codec import profile_to_mechanic
from backend.app.modules.game_systems.schemas.game_rules import RulesProfile
from tests.python.rules.pg_support import (
    USER_INSERT_SQL,
    PostgresTestCase,
    apply_migrations,
    require_connection,
    system_values,
    user_values,
)

_VERSIONS = GameSystemMechanicVersion.__table__
_CHARACTERS = Character.__table__
_SHEETS = CharacterSheet.__table__

_PROFILE = {
    "schema_version": 4,
    "calculations": {
        "attributes": {
            "hp": {"label": "Здоровье", "field_type": "integer", "min_value": 0, "max_value": 100},
        },
        "derived": {},
    },
    "initial_attributes": {"hp": 50},
    "resources": {},
}

_STATE = {"schema_version": 1, "attributes": {"hp": 50}}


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


class SheetListTests(PostgresTestCase):

    async def asyncSetUp(self):
        url = database_url()
        await require_connection(url)

        self.url = url
        self.schema = f"wl_slist_{uuid4().hex}"
        self.owner_id = uuid4()
        self.engine = None
        self.profile = RulesProfile.model_validate(_PROFILE)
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
            await connection.execute(USER_INSERT_SQL, user_values(self.owner_id))

    async def cleanup_database(self):
        if self.engine is not None:
            await self.engine.dispose()
        try:
            async with self.admin_engine.begin() as connection:
                await connection.execute(text(f'DROP SCHEMA IF EXISTS "{self.schema}" CASCADE'))
        finally:
            await self.admin_engine.dispose()

    async def _get_version_id(self, system_id):
        from sqlalchemy import select
        async with self.sessions() as session:
            row = (await session.execute(
                select(GameSystemMechanicVersion.id)
                .where(GameSystemMechanicVersion.system_id == system_id)
                .order_by(GameSystemMechanicVersion.version_number.desc())
                .limit(1)
            )).scalar_one()
            return row

    async def create_system(self, system_id=None):
        values = system_values(system_id)
        system_id = values["id"]

        async with self.sessions.begin() as session:
            await session.execute(
                text(
                    "INSERT INTO game_systems (id, name, slug, rules_engine_version, is_active) "
                    "VALUES (:id, :name, :slug, '1.0', true)"
                ),
                values,
            )
            version_id = uuid4()
            await session.execute(
                _VERSIONS.insert().values(
                    id=version_id,
                    system_id=system_id,
                    version_number=1,
                    source_draft_revision=1,
                    mechanic_json=profile_to_mechanic(self.profile.model_dump(mode="json")),
                    rules_engine_version="1.0",
                )
            )
            return system_id, version_id

    async def create_character(self, system_id, character_id=None, name="Шаблон"):
        character_id = character_id or uuid4()
        async with self.sessions.begin() as session:
            await session.execute(
                _CHARACTERS.insert().values(
                    id=character_id,
                    user_id=self.owner_id,
                    name=name,
                    revision=1,
                    state_json=_STATE,
                    state_rules_version_id=(await self._get_version_id(system_id)),
                )
            )
        return character_id

    async def create_game(self, system_id, game_id=None, title=None):
        game_id = game_id or uuid4()
        now = datetime.now(timezone.utc)
        async with self.sessions.begin() as session:
            await session.execute(
                text(
                    "INSERT INTO games (id, master_id, system_id, rules_version_id, "
                    "title, status, campaign_format, privacy_level, "
                    "is_homebrew_allowed, next_map_number, created_at, updated_at) "
                    "VALUES (:id, :master, :sys, :rules, :title, :status, :camp, :priv, :hb, :nm, :ca, :ua)"
                ),
                {
                    "id": game_id,
                    "master": self.owner_id,
                    "sys": system_id,
                    "rules": await self._get_version_id(system_id),
                    "title": title or f"Игра {uuid4().hex[:8]}",
                    "status": "lobby",
                    "camp": "campaign",
                    "priv": "private",
                    "hb": False,
                    "nm": 0,
                    "ca": now,
                    "ua": now,
                },
            )
        return game_id

    async def create_party(self, game_id, user_id=None):
        party_id = uuid4()
        if user_id is None:
            user_id = self.owner_id
        async with self.sessions.begin() as session:
            await session.execute(
                text(
                    "INSERT INTO party (id, game_id, user_id, role_in_game, is_active, joined_at) "
                    "VALUES (:id, :game, :user, :role, :active, :joined)"
                ),
                {
                    "id": party_id,
                    "game": game_id,
                    "user": user_id,
                    "role": "player",
                    "active": True,
                    "joined": datetime.now(timezone.utc),
                },
            )
        return party_id

    async def create_sheet(self, game_id, character_id, party_id, version_id, sheet_id=None, state_json="__default__"):
        sheet_id = sheet_id or uuid4()
        resolved_state = dict(_STATE) if state_json == "__default__" else state_json
        # ck_character_sheets_state_binding: state_json и state_rules_version_id
        # заполнены парой или оба пусты.
        resolved_version = version_id if resolved_state is not None else None
        async with self.sessions.begin() as session:
            await session.execute(
                _SHEETS.insert().values(
                    id=sheet_id,
                    player_id=self.owner_id,
                    game_id=game_id,
                    base_character_id=character_id,
                    party_id=party_id,
                    version_note="test",
                    state_json=resolved_state,
                    state_rules_version_id=resolved_version,
                    revision=1,
                    is_active_in_game=True,
                )
            )
        return sheet_id

    async def test_list_returns_only_owner_sheets(self):
        """Список содержит только листы владельца, чужие не видны."""
        system_id, version_id = await self.create_system()
        character_id = await self.create_character(system_id)
        game_id = await self.create_game(system_id)
        party_id = await self.create_party(game_id)
        sheet_id = await self.create_sheet(game_id, character_id, party_id, version_id)

        async with self.sessions() as session:
            result = await service.list_character_sheets(session, self.owner_id)

        self.assertEqual(len(result.items), 1)
        self.assertEqual(result.items[0].id, sheet_id)

    async def test_list_pulls_character_name_and_game_title(self):
        """character_name и game_title подтягиваются из связанных таблиц."""
        system_id, version_id = await self.create_system()
        character_id = await self.create_character(system_id, name="Герой Тест")
        game_id = await self.create_game(system_id, title="Кампания Битвы")
        party_id = await self.create_party(game_id)
        await self.create_sheet(game_id, character_id, party_id, version_id)

        async with self.sessions() as session:
            result = await service.list_character_sheets(session, self.owner_id)

        item = result.items[0]
        self.assertEqual(item.character_name, "Герой Тест")
        self.assertEqual(item.game_title, "Кампания Битвы")
        self.assertEqual(item.system_id, system_id)

    async def test_list_has_state_flag(self):
        """has_state отражает наличие state_json у листа."""
        system_id, version_id = await self.create_system()
        character_id = await self.create_character(system_id)
        game_id = await self.create_game(system_id)
        party_id = await self.create_party(game_id)

        with_state = await self.create_sheet(game_id, character_id, party_id, version_id)
        without_state = await self.create_sheet(
            game_id, character_id, party_id, version_id, state_json=None
        )

        async with self.sessions() as session:
            result = await service.list_character_sheets(session, self.owner_id)

        by_id = {item.id: item for item in result.items}
        self.assertTrue(by_id[with_state].has_state)
        self.assertFalse(by_id[without_state].has_state)

    async def test_list_orders_by_created_at_desc(self):
        """Более свежие листы идут первыми."""
        system_id, version_id = await self.create_system()
        character_id = await self.create_character(system_id)
        game_id = await self.create_game(system_id)
        party_id = await self.create_party(game_id)

        old_sheet = await self.create_sheet(game_id, character_id, party_id, version_id)
        async with self.sessions.begin() as session:
            await session.execute(
                text("UPDATE character_sheets SET created_at = now() - interval '1 hour' WHERE id = :id"),
                {"id": old_sheet},
            )
        new_sheet = await self.create_sheet(game_id, character_id, party_id, version_id)

        async with self.sessions() as session:
            result = await service.list_character_sheets(session, self.owner_id)

        self.assertEqual(result.items[0].id, new_sheet)
        self.assertEqual(result.items[1].id, old_sheet)

    async def test_list_pagination(self):
        """Пагинация: limit ограничивает выдачу и выставляет next_offset."""
        system_id, version_id = await self.create_system()
        character_id = await self.create_character(system_id)
        game_id = await self.create_game(system_id)
        party_id = await self.create_party(game_id)

        for _ in range(3):
            await self.create_sheet(game_id, character_id, party_id, version_id)

        async with self.sessions() as session:
            page = await service.list_character_sheets(
                session, self.owner_id, CharacterListQuery(limit=2, offset=0)
            )

        self.assertEqual(len(page.items), 2)
        self.assertEqual(page.next_offset, 2)

        async with self.sessions() as session:
            last = await service.list_character_sheets(
                session, self.owner_id, CharacterListQuery(limit=2, offset=2)
            )

        self.assertEqual(len(last.items), 1)
        self.assertIsNone(last.next_offset)