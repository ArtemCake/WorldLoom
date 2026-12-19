# tests/python/games/test_combat_initiative.py

"""Бросок инициативы по правилам системы при запуске боя (ТЗ §6.4, ПР-17).

Порядок инициативы определяет система с вмешательством мастера: кубики
считает общее вычислительное ядро (ТЗ §10) по закреплённой публикации
правил — тот же исполнитель, что обслуживает проверки за столом.
Проверяется, что бросок доступен только при расчётном порядке ходов,
требует закреплённой публикации и совместимого состояния листа,
сохраняет результат в журнал бросков сессии, а участников без листа
мастер упорядочивает сам.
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
from backend.app.modules.characters.models import CharacterSheet
from backend.app.modules.game_systems.models.game_systems import GameSystem
from backend.app.modules.game_systems.models.system_versions import GameSystemMechanicVersion
from backend.app.modules.game_systems.rules.mechanic_codec import profile_to_mechanic
from backend.app.modules.game_systems.schemas.game_rules import RulesProfile
from backend.app.modules.games.errors import (
    GameAccessDenied,
    GameStateConflict,
    InvalidGameInput,
)
from backend.app.modules.games.models.lobby import (
    DiceRoll,
    Game,
    InitiativeTracker,
    Party,
    Session as GameSession,
)
from backend.app.modules.games.services.initiative_service import start_combat
from tests.python.rules.pg_support import (
    PostgresTestCase,
    apply_migrations,
    require_connection,
)


configure_models()

_GAME_SYSTEMS = GameSystem.__table__
_VERSIONS = GameSystemMechanicVersion.__table__
_GAMES = Game.__table__
_PARTIES = Party.__table__
_SESSIONS = GameSession.__table__
_SHEETS = CharacterSheet.__table__

#: Профиль как в test_check_service: мудрость 14 и мастерство 2 дают
#: восприятие +4 — модификатор инициативы сверяется по нему.
_PROFILE = {
    "schema_version": 4,
    "calculations": {
        "attributes": {
            "wisdom": {"label": "Мудрость", "field_type": "integer", "min_value": 3, "max_value": 30},
            "proficiency": {"label": "Бонус мастерства", "field_type": "integer", "min_value": 0, "max_value": 12},
        },
        "derived": {
            "perception": {
                "label": "Восприятие",
                "formula": {
                    "operation": "sum",
                    "arguments": [
                        {"operation": "floor_div", "arguments": [{"operation": "subtract", "arguments": ["attribute.wisdom", 10]}, 2]},
                        "attribute.proficiency",
                    ],
                },
            },
        },
    },
    "initial_attributes": {"wisdom": 14, "proficiency": 2},
    "resources": {},
}

_STATE = {"schema_version": 1, "attributes": {"wisdom": 14, "proficiency": 2}}
_EXPECTED_MODIFIER = 4


class CombatInitiativeTests(PostgresTestCase):
    """Бросок инициативы по правилам системы на PostgreSQL."""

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

        self.schema = f"wl_initiative_{uuid4().hex}"
        self.master_id = uuid4()
        self.player_id = uuid4()
        self.other_player_id = uuid4()
        self.system_id = uuid4()
        self.version_id = uuid4()
        self.other_version_id = uuid4()
        self.game_id = uuid4()
        self.bare_game_id = uuid4()
        self.session_id = uuid4()
        self.bare_session_id = uuid4()
        self.party_id = uuid4()
        self.other_party_id = uuid4()
        self.sheet_id = uuid4()
        self.other_sheet_id = uuid4()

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

        mechanic = profile_to_mechanic(RulesProfile.model_validate(_PROFILE).model_dump(mode="json"))

        async with self.engine.begin() as connection:
            await connection.run_sync(apply_migrations)
            await self._user(connection, self.master_id)
            await self._user(connection, self.player_id)
            await self._user(connection, self.other_player_id)
            await connection.execute(
                insert(_GAME_SYSTEMS).values(
                    id=self.system_id,
                    name=f"Система {uuid4().hex[:8]}",
                    slug=f"sys-{uuid4().hex[:8]}",
                    rules_engine_version="1.0",
                    is_active=True,
                )
            )
            await connection.execute(
                insert(_VERSIONS).values([
                    {
                        "id": self.version_id,
                        "system_id": self.system_id,
                        "version_number": 1,
                        "source_draft_revision": 1,
                        "mechanic_json": mechanic,
                        "rules_engine_version": "1.0",
                    },
                    {
                        "id": self.other_version_id,
                        "system_id": self.system_id,
                        "version_number": 2,
                        "source_draft_revision": 2,
                        "mechanic_json": mechanic,
                        "rules_engine_version": "1.0",
                    },
                ])
            )
            await connection.execute(
                insert(_GAMES).values([
                    {
                        "id": self.game_id,
                        "system_id": self.system_id,
                        "master_id": self.master_id,
                        "rules_version_id": self.version_id,
                        "title": f"Игра {uuid4().hex[:8]}",
                        "status": "active",
                        "privacy_level": "private",
                    },
                    {
                        "id": self.bare_game_id,
                        "system_id": self.system_id,
                        "master_id": self.master_id,
                        "rules_version_id": None,
                        "title": f"Игра без публикации {uuid4().hex[:8]}",
                        "status": "active",
                        "privacy_level": "private",
                    },
                ])
            )
            await connection.execute(
                insert(_PARTIES).values([
                    {
                        "id": self.party_id,
                        "game_id": self.game_id,
                        "user_id": self.player_id,
                        "role_in_game": "player",
                        "is_active": True,
                    },
                    {
                        "id": self.other_party_id,
                        "game_id": self.game_id,
                        "user_id": self.other_player_id,
                        "role_in_game": "player",
                        "is_active": True,
                    },
                ])
            )
            await connection.execute(
                insert(_SESSIONS).values([
                    {
                        "id": self.session_id,
                        "game_id": self.game_id,
                        "title": "Сессия теста",
                        "is_active": True,
                    },
                    {
                        "id": self.bare_session_id,
                        "game_id": self.bare_game_id,
                        "title": "Сессия без публикации",
                        "is_active": True,
                    },
                ])
            )
            await connection.execute(
                insert(_SHEETS).values([
                    {
                        "id": self.sheet_id,
                        "player_id": self.player_id,
                        "game_id": self.game_id,
                        "party_id": self.party_id,
                        "revision": 1,
                        "state_json": _STATE,
                        "state_rules_version_id": self.version_id,
                    },
                    {
                        "id": self.other_sheet_id,
                        "player_id": self.other_player_id,
                        "game_id": self.game_id,
                        "party_id": self.other_party_id,
                        "revision": 1,
                        "state_json": _STATE,
                        "state_rules_version_id": self.version_id,
                    },
                ])
            )

    async def _user(self, connection, user_id) -> None:
        await connection.execute(
            text(
                "INSERT INTO users (id, email_encrypted, email_hash, nickname, "
                "is_email_verified, is_active, is_2fa_enabled) "
                "VALUES (:id, :email, :email_hash, :nickname, false, true, false)"
            ),
            {
                "id": str(user_id),
                "email": f"encrypted-{uuid4().hex}",
                "email_hash": uuid4().hex,
                "nickname": f"user-{uuid4().hex[:12]}",
            },
        )

    async def cleanup_database(self):
        if self.engine is not None:
            await self.engine.dispose()

        try:
            async with self.admin_engine.begin() as connection:
                await connection.execute(text(f'DROP SCHEMA IF EXISTS "{self.schema}" CASCADE'))
        finally:
            await self.admin_engine.dispose()

    async def _start(self, session_id, participants, actor_id=None, **kwargs) -> None:
        async with self.sessions() as session:
            await start_combat(
                session,
                session_id,
                self.master_id if actor_id is None else actor_id,
                participants,
                **kwargs,
            )
            await session.commit()

    async def _tracker(self, session_id=None) -> InitiativeTracker | None:
        target = self.session_id if session_id is None else session_id

        async with self.sessions() as session:
            return (
                await session.execute(
                    select(InitiativeTracker).where(InitiativeTracker.session_id == target)
                )
            ).scalar_one_or_none()

    async def _rolls(self) -> list[DiceRoll]:
        async with self.sessions() as session:
            return list(
                (
                    await session.execute(
                        select(DiceRoll).where(DiceRoll.session_id == self.session_id)
                    )
                )
                .scalars()
                .all()
            )

    def _participants(self):
        return [
            {"name": "Герой", "character_sheet_id": str(self.sheet_id)},
            {"name": "Гоблин", "initiative": 5},
            {"name": "Орк", "character_sheet_id": str(self.other_sheet_id)},
        ]

    # ------------------------------------------------------------------ #
    #  Бросок по правилам системы
    # ------------------------------------------------------------------ #

    async def test_roll_initiative_orders_by_system_rules(self):
        """Кости для участников с листами считает сервер, порядок — по убыванию."""
        await self._start(
            self.session_id,
            self._participants(),
            order_sort="initiative",
            roll_initiative=True,
            initiative_modifier="stat.perception",
        )

        tracker = await self._tracker()
        self.assertIsNotNone(tracker)

        order = tracker.turn_order_json
        values = {item["name"]: item["initiative"] for item in order}

        # Бросок настоящий: важен состав очереди и её порядок, а не конкретные грани.
        self.assertEqual(set(values), {"Герой", "Гоблин", "Орк"})
        self.assertEqual(values["Гоблин"], 5)

        for name in ("Герой", "Орк"):
            self.assertTrue(
                1 + _EXPECTED_MODIFIER <= values[name] <= 20 + _EXPECTED_MODIFIER,
                f"Инициатива {name} вне диапазона броска с модификатором: {values[name]}",
            )

        # Расчёт упорядочил участников по убыванию инициативы.
        for left, right in zip(order, order[1:]):
            self.assertGreaterEqual(left["initiative"], right["initiative"])

        rolls = await self._rolls()
        self.assertEqual(len(rolls), 2)

        by_sheet = {roll.context_target_id: roll for roll in rolls}

        for sheet_id, name in ((self.sheet_id, "Герой"), (self.other_sheet_id, "Орк")):
            roll = by_sheet[sheet_id]
            self.assertEqual(roll.context_type, "initiative")
            self.assertEqual(roll.roller_id, self.master_id)
            self.assertEqual(roll.formula, "1d20+4")
            self.assertEqual(roll.result_total, values[name])
            self.assertEqual(len(roll.individual_results), 1)
            self.assertEqual(roll.result_total - roll.individual_results[0], _EXPECTED_MODIFIER)

    async def test_roll_without_modifier_uses_plain_d20(self):
        """Без модификатора инициатива равна грани кубика."""
        await self._start(
            self.session_id,
            [
                {"name": "Герой", "character_sheet_id": str(self.sheet_id)},
                {"name": "Орк", "character_sheet_id": str(self.other_sheet_id)},
            ],
            order_sort="initiative",
            roll_initiative=True,
        )

        tracker = await self._tracker()
        for item in tracker.turn_order_json:
            self.assertTrue(1 <= item["initiative"] <= 20)

        rolls = await self._rolls()
        self.assertEqual(len(rolls), 2)
        for roll in rolls:
            self.assertEqual(roll.formula, "1d20")
            self.assertIsNone(roll.advantage)

    async def test_roll_keeps_manual_values_for_sheetsless(self):
        """Вмешательство мастера: участники без листа сохраняют заданные значения."""
        await self._start(
            self.session_id,
            [
                {"name": "Герой", "character_sheet_id": str(self.sheet_id)},
                {"name": "Гоблин", "initiative": 18},
            ],
            order_sort="initiative",
            roll_initiative=True,
        )

        tracker = await self._tracker()
        order = tracker.turn_order_json
        values = {item["name"]: item["initiative"] for item in order}

        # Значение мастера сохраняется, бросок касается только листа.
        self.assertEqual(values["Гоблин"], 18)
        self.assertTrue(1 + _EXPECTED_MODIFIER <= values["Герой"] <= 20 + _EXPECTED_MODIFIER)

        rolls = await self._rolls()
        self.assertEqual(len(rolls), 1)
        self.assertEqual(rolls[0].context_target_id, self.sheet_id)

    async def test_player_cannot_roll_initiative(self):
        """Бросок инициативы доступен только мастеру игры."""
        async with self.sessions() as session:
            with self.assertRaises(GameAccessDenied):
                await start_combat(
                    session,
                    self.session_id,
                    self.player_id,
                    self._participants(),
                    order_sort="initiative",
                    roll_initiative=True,
                )
            await session.rollback()

        self.assertIsNone(await self._tracker())

    # ------------------------------------------------------------------ #
    #  Границы броска
    # ------------------------------------------------------------------ #

    async def test_roll_requires_initiative_sort(self):
        """При ручном порядке бросок инициативы недопустим."""
        async with self.sessions() as session:
            with self.assertRaises(InvalidGameInput):
                await start_combat(
                    session,
                    self.session_id,
                    self.master_id,
                    self._participants(),
                    order_sort="manual",
                    roll_initiative=True,
                )
            await session.rollback()

        self.assertIsNone(await self._tracker())
        self.assertEqual(await self._rolls(), [])

    async def test_roll_without_publication_is_conflict(self):
        """Без закреплённой публикации правил бросать нечем."""
        async with self.sessions() as session:
            with self.assertRaises(GameStateConflict):
                await start_combat(
                    session,
                    self.bare_session_id,
                    self.master_id,
                    [{"name": "Герой", "initiative": 10}],
                    order_sort="initiative",
                    roll_initiative=True,
                )
            await session.rollback()

    async def test_sheet_from_other_publication_is_conflict(self):
        """Лист другой публикации не бросается: состояние непереносимо."""
        async with self.sessions.begin() as connection:
            result = await connection.execute(
                insert(_SHEETS).values(
                    id=uuid4(),
                    player_id=self.player_id,
                    game_id=self.game_id,
                    party_id=self.party_id,
                    revision=1,
                    state_json=_STATE,
                    state_rules_version_id=self.other_version_id,
                ).returning(CharacterSheet.__table__.c.id)
            )
            stale_sheet_id = result.scalar_one()

        async with self.sessions() as session:
            with self.assertRaises(GameStateConflict):
                await start_combat(
                    session,
                    self.session_id,
                    self.master_id,
                    [{"name": "Герой", "character_sheet_id": str(stale_sheet_id)}],
                    order_sort="initiative",
                    roll_initiative=True,
                )
            await session.rollback()

        self.assertIsNone(await self._tracker())

    async def test_sheet_without_state_is_conflict(self):
        """Лист без числового состояния не бросается.

        Ограничение схемы связывает состояние и публикацию: лист, ни разу
        не инициализированный, имеет обе привязки пустыми.
        """
        async with self.sessions.begin() as connection:
            result = await connection.execute(
                insert(_SHEETS).values(
                    id=uuid4(),
                    player_id=self.player_id,
                    game_id=self.game_id,
                    party_id=self.party_id,
                    revision=1,
                    state_json=None,
                    state_rules_version_id=None,
                ).returning(CharacterSheet.__table__.c.id)
            )
            new_sheet_id = result.scalar_one()

        async with self.sessions() as session:
            with self.assertRaises(GameStateConflict):
                await start_combat(
                    session,
                    self.session_id,
                    self.master_id,
                    [{"name": "Герой", "character_sheet_id": str(new_sheet_id)}],
                    order_sort="initiative",
                    roll_initiative=True,
                )
            await session.rollback()

        self.assertIsNone(await self._tracker())

    async def test_sheet_from_other_game_is_conflict(self):
        """Лист чужой игры не бросается."""
        async with self.sessions.begin() as connection:
            result = await connection.execute(
                insert(_SHEETS).values(
                    id=uuid4(),
                    player_id=self.player_id,
                    game_id=self.bare_game_id,
                    party_id=self.party_id,
                    revision=1,
                    state_json=_STATE,
                    state_rules_version_id=self.version_id,
                ).returning(CharacterSheet.__table__.c.id)
            )
            foreign_sheet_id = result.scalar_one()

        async with self.sessions() as session:
            with self.assertRaises(GameStateConflict):
                await start_combat(
                    session,
                    self.session_id,
                    self.master_id,
                    [{"name": "Герой", "character_sheet_id": str(foreign_sheet_id)}],
                    order_sort="initiative",
                    roll_initiative=True,
                )
            await session.rollback()

        self.assertIsNone(await self._tracker())

    async def test_unknown_modifier_is_rejected(self):
        """Неизвестная ссылка показателя отклоняется до сохранения очереди."""
        async with self.sessions() as session:
            with self.assertRaises(InvalidGameInput):
                await start_combat(
                    session,
                    self.session_id,
                    self.master_id,
                    self._participants(),
                    order_sort="initiative",
                    roll_initiative=True,
                    initiative_modifier="stat.absent",
                )
            await session.rollback()

        self.assertIsNone(await self._tracker())
        self.assertEqual(await self._rolls(), [])

    async def test_plain_number_modifier_is_rejected(self):
        """Число в модификаторе запрещено: его считает профиль, а не мастер."""
        async with self.sessions() as session:
            with self.assertRaises(InvalidGameInput):
                await start_combat(
                    session,
                    self.session_id,
                    self.master_id,
                    self._participants(),
                    order_sort="initiative",
                    roll_initiative=True,
                    initiative_modifier="7",
                )
            await session.rollback()

        self.assertIsNone(await self._tracker())