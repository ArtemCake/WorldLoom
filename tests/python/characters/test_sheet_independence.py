# tests/python/characters/test_sheet_independence.py

"""ПР-11: две игровые копии независимы.

При создании листа из шаблона создаётся отдельное дерево данных,
а не общая ссылка. Изменение листа в одной игре не видно в другой
и не меняет шаблон.

Используется та же схема изоляции, что и test_resource_service.py.
"""

from __future__ import annotations

import os
import unittest
from datetime import datetime, timezone
from uuid import uuid4

from sqlalchemy import select, text
from sqlalchemy.engine import make_url
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.pool import NullPool

from backend.app.infrastructure.database.model_registry import configure_models

configure_models()

from backend.app.modules.characters.models import Character, CharacterSheet, SheetResourceValue
from backend.app.modules.characters.services import resource_service as resources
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


# ═══════════════════════════════════════════════
# Профиль: один атрибут и один ресурс.
# ═══════════════════════════════════════════════

_PROFILE = {
    "schema_version": 4,
    "calculations": {
        "attributes": {
            "hp": {"label": "Здоровье", "field_type": "integer", "min_value": 0, "max_value": 100},
        },
        "derived": {},
    },
    "initial_attributes": {"hp": 50},
    "resources": {
        "mp": {
            "label": "Мана",
            "maximum": 20,
            "initial": "full",
        },
    },
}

_STATE = {"schema_version": 1, "attributes": {"hp": 50}}


# ═══════════════════════════════════════════════
# Database helpers
# ═══════════════════════════════════════════════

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


class SheetIndependenceTests(PostgresTestCase):

    async def asyncSetUp(self):
        url = database_url()
        await require_connection(url)

        self.url = url
        self.schema = f"wl_p11_{uuid4().hex}"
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

    # ─── инфраструктура ─────────────────────────────

    async def create_system(self, system_id=None):
        """Создать систему и публикацию правил."""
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

    async def create_character(self, system_id, character_id=None):
        """Создать персонажа (шаблон) с начальной state."""
        character_id = character_id or uuid4()
        async with self.sessions.begin() as session:
            await session.execute(
                _CHARACTERS.insert().values(
                    id=character_id,
                    user_id=self.owner_id,
                    name="Шаблон",
                    revision=1,
                    state_json=_STATE,
                    state_rules_version_id=(await self._get_version_id(system_id)),
                )
            )
        return character_id

    async def _get_version_id(self, system_id):
        async with self.sessions() as session:
            row = (await session.execute(
                select(GameSystemMechanicVersion.id)
                .where(GameSystemMechanicVersion.system_id == system_id)
                .order_by(GameSystemMechanicVersion.version_number.desc())
                .limit(1)
            )).scalar_one()
            return row

    async def create_game(self, system_id, game_id=None, rules_version_id=None):
        """Создать игру на системе."""
        game_id = game_id or uuid4()
        if rules_version_id is None:
            rules_version_id = await self._get_version_id(system_id)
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
                    "rules": rules_version_id,
                    "title": f"Игра {uuid4().hex[:8]}",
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

    async def create_party(self, game_id, user_id=None, party_id=None):
        """Создать запись в party для пользователя."""
        party_id = party_id or uuid4()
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

    async def create_sheet(self, game_id, character_id, party_id, version_id, sheet_id=None):
        """Создать лист из шаблона (копия state, отдельная запись)."""
        sheet_id = sheet_id or uuid4()
        async with self.sessions.begin() as session:
            await session.execute(
                _SHEETS.insert().values(
                    id=sheet_id,
                    player_id=self.owner_id,
                    game_id=game_id,
                    base_character_id=character_id,
                    party_id=party_id,
                    version_note="test",
                    state_json=dict(_STATE),
                    state_rules_version_id=version_id,
                    revision=1,
                    is_active_in_game=True,
                )
            )
        return sheet_id

    # ─── тесты ───────────────────────────────────────

    async def test_sheet_state_independent_across_games(self):
        """Изменение листа в одной игре не меняет лист в другой.

        ПР-11: две игровые копии независимы.
        """
        # 1. Система + шаблон
        system_id, version_id = await self.create_system()
        character_id = await self.create_character(system_id)

        # 2. Две игры на одной системе
        game1_id = await self.create_game(system_id)
        game2_id = await self.create_game(system_id)

        # 3. Party для каждой
        party1_id = await self.create_party(game1_id)
        party2_id = await self.create_party(game2_id)

        # 4. Два листа из одного шаблона
        sheet1_id = await self.create_sheet(game1_id, character_id, party1_id, version_id)
        sheet2_id = await self.create_sheet(game2_id, character_id, party2_id, version_id)

        # 5. Изменить state листа 1 (уменьшить hp)
        async with self.sessions.begin() as session:
            sheet1 = await session.get(CharacterSheet, sheet1_id)
            sheet1.state_json["attributes"]["hp"] = 30
            await session.flush()

        # 6. Лист 2 не изменён
        async with self.sessions() as session:
            sheet2 = await session.get(CharacterSheet, sheet2_id)
            self.assertEqual(sheet2.state_json["attributes"]["hp"], 50)

        # 7. Шаблон не изменён
        async with self.sessions() as session:
            char = await session.get(Character, character_id)
            self.assertEqual(char.state_json["attributes"]["hp"], 50)

    async def test_sheet_resources_independent_across_games(self):
        """Списание маны на листе 1 не затрагивает лист 2.

        ПР-11: ресурсы хранятся по owner_key = sheet.id,
        поэтому изменения листа изолированы.
        """
        system_id, version_id = await self.create_system()
        character_id = await self.create_character(system_id)

        game1_id = await self.create_game(system_id)
        game2_id = await self.create_game(system_id)

        party1_id = await self.create_party(game1_id)
        party2_id = await self.create_party(game2_id)

        sheet1_id = await self.create_sheet(game1_id, character_id, party1_id, version_id)
        sheet2_id = await self.create_sheet(game2_id, character_id, party2_id, version_id)

        # Инициализация ресурсов для обоих листов
        async with self.sessions.begin() as session:
            sheet1 = await session.get(CharacterSheet, sheet1_id)
            await resources.init_resources(session, sheet1)

        async with self.sessions.begin() as session:
            sheet2 = await session.get(CharacterSheet, sheet2_id)
            await resources.init_resources(session, sheet2)

        # Списание маны на листе 1
        async with self.sessions.begin() as session:
            sheet1 = await session.get(CharacterSheet, sheet1_id)
            await resources.spend_resources(session, sheet1, {"mp": 5})

        # Лист 1: списание применилось именно здесь (20 − 5).
        async with self.sessions() as session:
            row1 = (await session.execute(
                select(SheetResourceValue.value).where(
                    SheetResourceValue.owner_key == sheet1_id,
                    SheetResourceValue.code == "mp",
                )
            )).scalar_one()
            self.assertEqual(row1, 15)

        # Лист 2: мана не изменена
        async with self.sessions() as session:
            row = (await session.execute(
                select(SheetResourceValue.value).where(
                    SheetResourceValue.owner_key == sheet2_id,
                    SheetResourceValue.code == "mp",
                )
            )).scalar_one()
            self.assertEqual(row, 20)

        # Шаблон: ресурсы не инициализированы и не появились из-за листов.
        async with self.sessions() as session:
            char = await session.get(Character, character_id)
            row = (await session.execute(
                select(SheetResourceValue.value).where(
                    SheetResourceValue.owner_key == character_id,
                    SheetResourceValue.code == "mp",
                )
            )).scalar_one_or_none()
            self.assertIsNone(row)

    async def test_template_not_affected_by_sheet_changes(self):
        """Изменение листа не меняет состояние шаблона.

        ПР-11: лист создаётся копированием state (deep copy),
        а не ссылкой на исходный словарь.
        """
        system_id, version_id = await self.create_system()
        character_id = await self.create_character(system_id)

        game_id = await self.create_game(system_id)
        party_id = await self.create_party(game_id)
        sheet_id = await self.create_sheet(game_id, character_id, party_id, version_id)

        # Меняем sheet
        async with self.sessions.begin() as session:
            sheet = await session.get(CharacterSheet, sheet_id)
            sheet.state_json["attributes"]["hp"] = 99
            await session.flush()

        # Шаблон: 50, не 99
        async with self.sessions() as session:
            char = await session.get(Character, character_id)
            self.assertEqual(char.state_json["attributes"]["hp"], 50)
