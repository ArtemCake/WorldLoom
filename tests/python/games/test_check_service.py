# tests/python/games/test_check_service.py

"""Бросок проверки за игровым столом считает общее вычислительное ядро (ТЗ §10).

Тот же профиль, то же состояние и то же выражение, что и для ручной пробы:
игра не имеет собственного представления о модификаторе и берёт его
расчётом формул закреплённой публикации правил.
"""

from __future__ import annotations
import os
import unittest
from uuid import uuid4

from sqlalchemy import insert, make_url, select, text
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.pool import NullPool

from backend.app.infrastructure.database.model_registry import configure_models

configure_models()

from backend.app.modules.characters.models import CharacterSheet
from backend.app.modules.game_systems.models.system_versions import GameSystemMechanicVersion
from backend.app.modules.game_systems.rules.check_engine import (ADVANTAGE_DOWN, ADVANTAGE_UP, CheckRequest, FixedRolls, resolve_check)
from backend.app.modules.game_systems.rules.mechanic_codec import profile_to_mechanic
from backend.app.modules.game_systems.schemas.game_rules import RulesProfile, SheetState
from backend.app.modules.games import errors
from backend.app.modules.games.models.lobby import DiceRoll, Game, Party, Session as GameSession
from backend.app.modules.games.schemas.dice import GameCheckIn
from backend.app.modules.games.services.check_service import roll_check
from tests.python.rules.pg_support import (USER_INSERT_SQL, PostgresTestCase, apply_migrations, require_connection, system_values, user_values)


_SHEETS = CharacterSheet.__table__
_VERSIONS = GameSystemMechanicVersion.__table__
_GAMES = Game.__table__
_PARTIES = Party.__table__
_SESSIONS = GameSession.__table__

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

#: Мудрость 14 → +2, мастерство 2 → восприятие +4.
_STATE = {"schema_version": 1, "attributes": {"wisdom": 14, "proficiency": 2}}
_EXPECTED_MODIFIER = 4


def database_url():
    raw = os.environ.get("WORLDLOOM_RULES_TEST_URL")
    if not raw:
        raise unittest.SkipTest("WORLDLOOM_RULES_TEST_URL not set")

    url = make_url(raw)
    if url.drivername != "postgresql+asyncpg":
        raise RuntimeError("driver must be postgresql+asyncpg")
    if not url.database or not url.database.endswith(("_test", "_tests")):
        raise RuntimeError("database name must end with _test or _tests")
    return url


database_url.__test__ = False


class CheckServiceTests(PostgresTestCase):
    """Проверка за столом на PostgreSQL с настоящей публикацией правил."""

    async def asyncSetUp(self):
        url = database_url()
        await require_connection(url)

        self.schema = f"wl_checks_{uuid4().hex}"
        self.master_id = uuid4()
        self.player_id = uuid4()
        self.stranger_id = uuid4()
        self.system_id = uuid4()
        self.other_system_id = uuid4()
        self.version_id = uuid4()
        self.other_version_id = uuid4()
        self.game_id = uuid4()
        self.session_id = uuid4()
        self.party_id = uuid4()
        self.sheet_id = uuid4()

        self.admin_engine = create_async_engine(url, poolclass=NullPool, hide_parameters=True)
        self.engine = None

        async with self.admin_engine.begin() as connection:
            await connection.execute(text(f'CREATE SCHEMA "{self.schema}"'))

        self.engine = create_async_engine(
            url,
            poolclass=NullPool,
            hide_parameters=True,
            isolation_level="READ COMMITTED",
            connect_args={"server_settings": {"search_path": self.schema, "lock_timeout": "5000", "statement_timeout": "10000"}},
        )
        self.sessions = async_sessionmaker(self.engine, expire_on_commit=False)

        async with self.engine.begin() as connection:
            await connection.run_sync(apply_migrations)
            await connection.execute(USER_INSERT_SQL, [
                user_values(self.master_id),
                user_values(self.player_id),
                user_values(self.stranger_id),
            ])

            system = system_values(self.system_id)
            other = system_values(self.other_system_id)
            await connection.execute(
                text("INSERT INTO game_systems (id, name, slug, rules_engine_version, is_active) "
                     "VALUES (:id, :name, :slug, '1.0', true)"),
                [
                    {"id": system["id"], "name": system["name"], "slug": system["slug"]},
                    {"id": other["id"], "name": other["name"], "slug": other["slug"]},
                ],
            )
            await connection.execute(_VERSIONS.insert(), [
                {
                    "id": self.version_id,
                    "system_id": self.system_id,
                    "version_number": 1,
                    "source_draft_revision": 1,
                    "mechanic_json": profile_to_mechanic(RulesProfile.model_validate(_PROFILE).model_dump(mode="json")),
                    "rules_engine_version": "1.0",
                },
                {
                    "id": self.other_version_id,
                    "system_id": self.other_system_id,
                    "version_number": 1,
                    "source_draft_revision": 1,
                    "mechanic_json": profile_to_mechanic(RulesProfile.model_validate(_PROFILE).model_dump(mode="json")),
                    "rules_engine_version": "1.0",
                },
            ])
            await connection.execute(_GAMES.insert().values(
                id=self.game_id,
                master_id=self.master_id,
                system_id=self.system_id,
                rules_version_id=self.version_id,
                title="Проверка ядра",
                status="active",
            ))
            await connection.execute(_PARTIES.insert().values(
                id=self.party_id,
                game_id=self.game_id,
                user_id=self.player_id,
                role_in_game="player",
                is_active=True,
            ))
            await connection.execute(_SESSIONS.insert().values(
                id=self.session_id,
                game_id=self.game_id,
                title="Встреча 1",
                is_active=True,
            ))
            await connection.execute(_SHEETS.insert().values(
                id=self.sheet_id,
                player_id=self.player_id,
                game_id=self.game_id,
                party_id=self.party_id,
                revision=1,
                state_json=_STATE,
                state_rules_version_id=self.version_id,
            ))

    async def asyncTearDown(self):
        if self.engine is not None:
            await self.engine.dispose()

        async with self.admin_engine.begin() as connection:
            await connection.execute(text(f'DROP SCHEMA IF EXISTS "{self.schema}" CASCADE'))

        await self.admin_engine.dispose()

    async def _roll(self, *, actor_id=None, **fields):
        defaults = {"party_id": self.party_id, "modifiers": ["stat.perception"]}
        defaults.update(fields)
        async with self.sessions() as session:
            roll = await roll_check(
                session,
                self.session_id,
                self.master_id if actor_id is None else actor_id,
                GameCheckIn(**defaults),
            )
            await session.commit()
            return roll

    async def _update(self, statement):
        async with self.sessions.begin() as session:
            await session.execute(statement)

    def _expectation(self, dice_values, *, dice="1d20", modifiers=("stat.perception",), advantage="normal"):
        """Разбор той же проверки чистым ядром — эталон для сверки с игрой."""
        return resolve_check(
            RulesProfile.model_validate(_PROFILE),
            SheetState.model_validate(_STATE),
            CheckRequest.build(dice=dice, modifiers=list(modifiers), advantage=advantage),
            randbelow=FixedRolls(dice_values),
            include_steps=True,
        )

    # --- Ядро считает, а не клиент -----------------------------------------

    async def test_modifier_comes_from_the_bound_publication(self):
        """Модификатор +4 взят формулой профиля, хотя клиент числа не передавал."""
        expected = self._expectation([15])
        roll = await self._roll()

        # Кость в игре настоящая, поэтому сверяется разложение, а не итог.
        self.assertEqual(roll.result_total - roll.individual_results[0], _EXPECTED_MODIFIER)
        self.assertEqual(roll.formula, expected.resolved_formula)
        self.assertEqual(roll.context_type, "check")

        # Проба того же профиля с явной гранью 15 даёт ровно тот же модификатор.
        self.assertEqual(expected.modifier_total, _EXPECTED_MODIFIER)
        self.assertEqual(expected.total, 19)

    async def test_probe_and_game_agree(self):
        """Проба автора и бросок игрока на том же профиле дают один итог."""
        expected = self._expectation([1, 2, 3, 4], dice="2d6")
        roll = await self._roll(dice="2d6")

        self.assertEqual(roll.formula, expected.resolved_formula)
        self.assertTrue(2 + _EXPECTED_MODIFIER <= roll.result_total <= 12 + _EXPECTED_MODIFIER)

    async def test_unknown_stat_is_rejected_without_record(self):
        from backend.app.modules.games.services import dice_service

        async with self.sessions() as session:
            with self.assertRaises(errors.InvalidGameInput):
                await roll_check(
                    session,
                    self.session_id,
                    self.master_id,
                    GameCheckIn(party_id=self.party_id, modifiers=["stat.absent"]),
                )
            await session.rollback()

        async with self.sessions() as session:
            rolls = await dice_service.list_session_rolls(session, self.session_id, self.master_id)

        self.assertEqual(rolls, [])

    async def test_plain_number_modifier_is_not_accepted(self):
        """Число в модификаторе запрещено: его считает профиль, а не клиент."""
        async with self.sessions() as session:
            with self.assertRaises(errors.InvalidGameInput):
                await roll_check(
                    session,
                    self.session_id,
                    self.master_id,
                    GameCheckIn(party_id=self.party_id, modifiers=["7"]),
                )
            await session.rollback()

    # --- Advantage ----------------------------------------------------------

    async def test_advantage_is_stored_on_the_roll(self):
        roll = await self._roll(advantage=ADVANTAGE_UP)

        self.assertEqual(roll.advantage, "advantage")
        self.assertEqual(len(roll.individual_results), 1)
        self.assertTrue(1 <= roll.result_total - _EXPECTED_MODIFIER <= 20)

    async def test_normal_mode_leaves_advantage_empty(self):
        roll = await self._roll()

        self.assertIsNone(roll.advantage)

    async def test_advantage_on_several_dice_is_rejected(self):
        async with self.sessions() as session:
            with self.assertRaises(errors.InvalidGameInput):
                await roll_check(
                    session,
                    self.session_id,
                    self.master_id,
                    GameCheckIn(party_id=self.party_id, dice="2d6", advantage=ADVANTAGE_DOWN),
                )
            await session.rollback()

    # --- Права и контекст ---------------------------------------------------

    async def test_hidden_check_requires_master(self):
        async with self.sessions() as session:
            with self.assertRaises(errors.GameAccessDenied):
                await roll_check(
                    session,
                    self.session_id,
                    self.player_id,
                    GameCheckIn(party_id=self.party_id, is_gm_hidden=True),
                )
            await session.rollback()

    async def test_player_may_roll_own_check(self):
        roll = await self._roll(actor_id=self.player_id)

        self.assertEqual(roll.roller_id, self.player_id)
        self.assertEqual(roll.party_id, self.party_id)

    async def test_stranger_is_rejected(self):
        async with self.sessions() as session:
            with self.assertRaises(errors.GameAccessDenied):
                await roll_check(
                    session,
                    self.session_id,
                    self.stranger_id,
                    GameCheckIn(party_id=self.party_id),
                )
            await session.rollback()

    async def test_player_cannot_roll_for_another_member(self):
        other_party = uuid4()

        async with self.sessions.begin() as session:
            await session.execute(_PARTIES.insert().values(
                id=other_party,
                game_id=self.game_id,
                user_id=self.stranger_id,
                role_in_game="player",
                is_active=True,
            ))

        async with self.sessions() as session:
            with self.assertRaises(errors.GameAccessDenied):
                await roll_check(
                    session,
                    self.session_id,
                    self.player_id,
                    GameCheckIn(party_id=other_party),
                )
            await session.rollback()

    # --- Закрепление правил -------------------------------------------------

    async def test_game_without_rules_publication_is_rejected(self):
        await self._update(
            _GAMES.update().where(_GAMES.c.id == self.game_id).values(rules_version_id=None)
        )

        async with self.sessions() as session:
            with self.assertRaises(errors.GameStateConflict):
                await roll_check(
                    session,
                    self.session_id,
                    self.master_id,
                    GameCheckIn(party_id=self.party_id),
                )
            await session.rollback()

    async def test_sheet_of_other_publication_is_rejected(self):
        await self._update(
            _SHEETS.update().where(_SHEETS.c.id == self.sheet_id).values(
                state_rules_version_id=self.other_version_id
            )
        )

        async with self.sessions() as session:
            with self.assertRaises(errors.GameStateConflict):
                await roll_check(
                    session,
                    self.session_id,
                    self.master_id,
                    GameCheckIn(party_id=self.party_id),
                )
            await session.rollback()

    async def test_sheet_without_state_is_rejected(self):
        await self._update(
            _SHEETS.update().where(_SHEETS.c.id == self.sheet_id).values(
                state_json=None,
                state_rules_version_id=None,
            )
        )

        async with self.sessions() as session:
            with self.assertRaises(errors.GameStateConflict):
                await roll_check(
                    session,
                    self.session_id,
                    self.master_id,
                    GameCheckIn(party_id=self.party_id),
                )
            await session.rollback()

    async def test_member_without_sheet_is_rejected(self):
        other_party = uuid4()

        async with self.sessions.begin() as session:
            await session.execute(_PARTIES.insert().values(
                id=other_party,
                game_id=self.game_id,
                user_id=self.stranger_id,
                role_in_game="player",
                is_active=True,
            ))

        async with self.sessions() as session:
            with self.assertRaises(errors.InvalidGameInput):
                await roll_check(
                    session,
                    self.session_id,
                    self.master_id,
                    GameCheckIn(party_id=other_party),
                )
            await session.rollback()

    async def test_finished_session_is_rejected(self):
        await self._update(
            _SESSIONS.update().where(_SESSIONS.c.id == self.session_id).values(is_active=False)
        )

        async with self.sessions() as session:
            with self.assertRaises(errors.GameStateConflict):
                await roll_check(
                    session,
                    self.session_id,
                    self.master_id,
                    GameCheckIn(party_id=self.party_id),
                )
            await session.rollback()

    async def test_broken_publication_is_reported_as_conflict(self):
        """Публикация в неподдерживаемом формате — разборчивый отказ, не 500.

        Опубликованные версии защищены триггерами от правки, поэтому
        «сломанная» публикация создаётся новой ревизией той же системы, а
        игра и лист перепривязываются к ней.
        """
        broken_version_id = uuid4()

        async with self.sessions.begin() as session:
            await session.execute(_VERSIONS.insert().values(
                id=broken_version_id,
                system_id=self.system_id,
                version_number=2,
                source_draft_revision=2,
                mechanic_json={"schema_version": 1, "calculations": {"attributes": {}, "derived": {}}},
                rules_engine_version="1.0",
            ))
            await session.execute(
                _GAMES.update().where(_GAMES.c.id == self.game_id).values(rules_version_id=broken_version_id)
            )
            await session.execute(
                _SHEETS.update().where(_SHEETS.c.id == self.sheet_id).values(
                    state_rules_version_id=broken_version_id
                )
            )

        async with self.sessions() as session:
            with self.assertRaises(errors.GameStateConflict):
                await roll_check(
                    session,
                    self.session_id,
                    self.master_id,
                    GameCheckIn(party_id=self.party_id),
                )
            await session.rollback()


if __name__ == "__main__":
    unittest.main()
