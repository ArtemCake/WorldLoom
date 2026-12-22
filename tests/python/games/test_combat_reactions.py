# tests/python/games/test_combat_reactions.py

"""Реакции, типы боевого порядка и ручное управление очередью (ТЗ §6.4).

Проверяет окна реакций (ручная подача приостанавливает действие, автомати-
ческая закрывается сразу), групповые фазы и одновременные заявки, добавление
участников и замену порядка без сброса хода, расчёт порядка по инициативе на
сервере, а также защиту схемы.
"""

from __future__ import annotations
import os
import unittest
from uuid import uuid4

from sqlalchemy import insert, select, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.engine import make_url
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.pool import NullPool

from backend.app.infrastructure.database.model_registry import configure_models
from backend.app.modules.game_systems.models.game_systems import GameSystem
from backend.app.modules.games.errors import (
    GameAccessDenied,
    GameNotFound,
    GameSessionNotFound,
    GameStateConflict,
    InvalidGameInput,
)
from backend.app.modules.games.models.combat import CombatReactionWindow
from backend.app.modules.games.models.lobby import (
    Game,
    InitiativeTracker,
    Party,
    Session as GameSession,
)
from backend.app.modules.games.schemas.combat import (
    ReactionConditionUpdate,
    ReactionDecision,
    ReactionWindowCreate,
)
from backend.app.modules.games.services.initiative_service import (
    add_combatant,
    end_combat,
    get_combat_state,
    next_turn,
    replace_order,
    start_combat,
)
from backend.app.modules.games.services.reaction_service import (
    decide_reaction,
    list_reactions,
    open_reaction,
    update_pending_reaction,
)
from tests.python.rules.pg_support import (
    PostgresTestCase,
    apply_migrations,
    require_connection,
)


configure_models()

_GAME_SYSTEMS = GameSystem.__table__
_GAMES = Game.__table__
_PARTIES = Party.__table__
_SESSIONS = GameSession.__table__
_INITIATIVE = InitiativeTracker.__table__
_WINDOWS = CombatReactionWindow.__table__

_COMBATANTS = [
    {"name": "Герой", "initiative": 15},
    {"name": "Орк", "initiative": 12},
    {"name": "Гоблин", "initiative": 8},
]


class CombatReactionsTests(PostgresTestCase):
    """Реакции и типы порядка на PostgreSQL."""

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

        self.schema = f"wl_combat_{uuid4().hex}"
        self.master_id = uuid4()
        self.player_id = uuid4()
        self.stranger_id = uuid4()
        self.system_id = uuid4()
        self.game_id = uuid4()
        self.session_id = uuid4()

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
            await self._user(connection, self.master_id)
            await self._user(connection, self.player_id)
            await self._user(connection, self.stranger_id)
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
                insert(_GAMES).values(
                    id=self.game_id,
                    system_id=self.system_id,
                    master_id=self.master_id,
                    title=f"Игра {uuid4().hex[:8]}",
                    status="active",
                    privacy_level="private",
                )
            )
            await connection.execute(
                insert(_PARTIES).values(
                    id=self.player_id,
                    game_id=self.game_id,
                    user_id=self.player_id,
                    role_in_game="player",
                    is_active=True,
                )
            )
            await connection.execute(
                insert(_SESSIONS).values(
                    id=self.session_id,
                    game_id=self.game_id,
                    title="Сессия теста",
                    is_active=True,
                )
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

    # ------------------------------------------------------------------ #
    #  Типы боевого порядка
    # ------------------------------------------------------------------ #

    async def test_start_combat_defaults_to_sequential(self):
        async with self.sessions() as session:
            tracker = await start_combat(session, self.session_id, self.master_id, _COMBATANTS)
            await session.commit()

        self.assertEqual(tracker.order_mode, "sequential")

    async def test_start_combat_rejects_unknown_order_mode(self):
        async with self.sessions() as session:
            with self.assertRaises(InvalidGameInput):
                await start_combat(
                    session, self.session_id, self.master_id, _COMBATANTS,
                    order_mode="random",
                )

    # ------------------------------------------------------------------ #
    #  Расчёт порядка по инициативе
    # ------------------------------------------------------------------ #

    async def test_start_combat_sorts_by_initiative(self):
        """Серверный расчёт: больше инициатива — раньше ход (ТЗ §6.4)."""
        unsorted = [
            {"name": "Гоблин", "initiative": 8},
            {"name": "Герой", "initiative": 15},
            {"name": "Орк", "initiative": 12},
        ]

        async with self.sessions() as session:
            tracker = await start_combat(
                session, self.session_id, self.master_id, unsorted,
                order_sort="initiative",
            )
            await session.commit()

        names = [item["name"] for item in tracker.turn_order_json]
        self.assertEqual(names, ["Герой", "Орк", "Гоблин"])
        self.assertEqual(tracker.current_index, 0)

    async def test_start_combat_keeps_manual_order(self):
        """Ручной режим: порядок мастера сохраняется без сортировки."""
        unsorted = [
            {"name": "Гоблин", "initiative": 8},
            {"name": "Герой", "initiative": 15},
            {"name": "Орк", "initiative": 12},
        ]

        async with self.sessions() as session:
            tracker = await start_combat(session, self.session_id, self.master_id, unsorted)
            await session.commit()

        names = [item["name"] for item in tracker.turn_order_json]
        self.assertEqual(names, ["Гоблин", "Герой", "Орк"])

    async def test_initiative_sort_keeps_order_of_equal_values(self):
        """Равная инициатива: расчёт устойчив и не переставляет участников."""
        combatants = [
            {"name": "Первый", "initiative": 10},
            {"name": "Второй", "initiative": 10},
            {"name": "Третий", "initiative": 10},
        ]

        async with self.sessions() as session:
            tracker = await start_combat(
                session, self.session_id, self.master_id, combatants,
                order_sort="initiative",
            )
            await session.commit()

        names = [item["name"] for item in tracker.turn_order_json]
        self.assertEqual(names, ["Первый", "Второй", "Третий"])

    async def test_initiative_sort_puts_missing_last(self):
        """Без инициативы участник идёт в конец, а не первым."""
        combatants = [
            {"name": "Без инициативы"},
            {"name": "Слабая", "initiative": -3},
            {"name": "Сильная", "initiative": 20},
        ]

        async with self.sessions() as session:
            tracker = await start_combat(
                session, self.session_id, self.master_id, combatants,
                order_sort="initiative",
            )
            await session.commit()

        names = [item["name"] for item in tracker.turn_order_json]
        self.assertEqual(names, ["Сильная", "Слабая", "Без инициативы"])

    async def test_grouped_initiative_sort_keeps_phases(self):
        """В групповом порядке расчёт идёт внутри фазы, фазы не меняются."""
        combatants = [
            {"name": "Слабый герой", "group": "герои", "initiative": 4},
            {"name": "Сильный герой", "group": "герои", "initiative": 18},
            {"name": "Слабый враг", "group": "враги", "initiative": 2},
            {"name": "Сильный враг", "group": "враги", "initiative": 16},
        ]

        async with self.sessions() as session:
            tracker = await start_combat(
                session, self.session_id, self.master_id, combatants,
                order_mode="grouped", order_sort="initiative",
            )
            await session.commit()

        names = [item["name"] for item in tracker.turn_order_json]
        self.assertEqual(names, ["Сильный герой", "Слабый герой", "Сильный враг", "Слабый враг"])

    async def test_start_combat_rejects_unknown_order_sort(self):
        async with self.sessions() as session:
            with self.assertRaises(InvalidGameInput):
                await start_combat(
                    session, self.session_id, self.master_id, _COMBATANTS,
                    order_sort="dice",
                )

    async def test_grouped_order_requires_group_for_every_entry(self):
        async with self.sessions() as session:
            with self.assertRaises(InvalidGameInput):
                await start_combat(
                    session, self.session_id, self.master_id,
                    [{"name": "Герой"}, {"name": "Орк", "group": "враги"}],
                    order_mode="grouped",
                )

    async def test_grouped_order_skips_same_group_members(self):
        """Участники одной группы действуют в одном окне."""
        combatants = [
            {"name": "Герой", "group": "герои"},
            {"name": "Эльф", "group": "герои"},
            {"name": "Орк", "group": "враги"},
            {"name": "Гоблин", "group": "враги"},
        ]

        async with self.sessions() as session:
            await start_combat(
                session, self.session_id, self.master_id, combatants,
                order_mode="grouped",
            )
            await session.commit()

        async with self.sessions() as session:
            tracker = await next_turn(session, self.session_id, self.master_id)
            await session.commit()

        # Фаза героев: следующий ход — первый враг, не второй герой.
        self.assertEqual(tracker.current_index, 2)
        self.assertEqual(tracker.round_number, 1)

    async def test_grouped_order_advances_round_after_last_group(self):
        combatants = [
            {"name": "Герой", "group": "герои"},
            {"name": "Эльф", "group": "герои"},
            {"name": "Орк", "group": "враги"},
        ]

        async with self.sessions() as session:
            await start_combat(
                session, self.session_id, self.master_id, combatants,
                order_mode="grouped",
            )
            await session.commit()

        async with self.sessions() as session:
            await next_turn(session, self.session_id, self.master_id)
            await session.commit()

        async with self.sessions() as session:
            tracker = await next_turn(session, self.session_id, self.master_id)
            await session.commit()

        self.assertEqual(tracker.round_number, 2)
        self.assertEqual(tracker.current_index, 0)
        self.assertEqual(tracker.turn_order_json[0]["name"], "Герой")

    async def test_grouped_order_rejects_repeated_group_block(self):
        """Группа одним блоком: повтор после другой фазы неоднозначен."""
        async with self.sessions() as session:
            with self.assertRaises(InvalidGameInput):
                await start_combat(
                    session, self.session_id, self.master_id,
                    [
                        {"name": "Герой", "group": "герои"},
                        {"name": "Орк", "group": "враги"},
                        {"name": "Эльф", "group": "герои"},
                    ],
                    order_mode="grouped",
                )

    async def test_simultaneous_order_finishes_round_without_switching(self):
        async with self.sessions() as session:
            await start_combat(
                session, self.session_id, self.master_id, _COMBATANTS,
                order_mode="simultaneous",
            )
            await session.commit()

        async with self.sessions() as session:
            tracker = await next_turn(session, self.session_id, self.master_id)
            await session.commit()

        self.assertEqual(tracker.current_index, 0)
        self.assertEqual(tracker.round_number, 2)

    # ------------------------------------------------------------------ #
    #  Добавление участников и замена порядка
    # ------------------------------------------------------------------ #

    async def test_add_combatant_at_end_keeps_current_turn(self):
        async with self.sessions() as session:
            await start_combat(session, self.session_id, self.master_id, _COMBATANTS)
            await session.commit()

        async with self.sessions() as session:
            await next_turn(session, self.session_id, self.master_id)
            await session.commit()

        async with self.sessions() as session:
            tracker = await add_combatant(
                session, self.session_id, self.master_id,
                {"name": "Волк", "initiative": 5},
            )
            await session.commit()

        self.assertEqual(tracker.current_index, 1)
        self.assertEqual(len(tracker.turn_order_json), 4)
        self.assertEqual(tracker.turn_order_json[3]["name"], "Волк")

    async def test_add_combatant_before_current_shifts_index(self):
        async with self.sessions() as session:
            await start_combat(session, self.session_id, self.master_id, _COMBATANTS)
            await session.commit()

        async with self.sessions() as session:
            await next_turn(session, self.session_id, self.master_id)
            await session.commit()

        async with self.sessions() as session:
            tracker = await add_combatant(
                session, self.session_id, self.master_id,
                {"name": "Волк", "initiative": 20},
                position=0,
            )
            await session.commit()

        self.assertEqual(tracker.current_index, 2)
        self.assertEqual(tracker.turn_order_json[2]["name"], "Орк")

    async def test_add_combatant_denied_for_non_master(self):
        async with self.sessions() as session:
            await start_combat(session, self.session_id, self.master_id, _COMBATANTS)
            await session.commit()

        async with self.sessions() as session:
            with self.assertRaises(GameAccessDenied):
                await add_combatant(
                    session, self.session_id, self.player_id,
                    {"name": "Волк"},
                )

    async def test_add_combatant_requires_combat(self):
        async with self.sessions() as session:
            with self.assertRaises(GameNotFound):
                await add_combatant(
                    session, self.session_id, self.master_id,
                    {"name": "Волк"},
                )

    async def test_add_grouped_combatant_requires_group(self):
        async with self.sessions() as session:
            await start_combat(
                session, self.session_id, self.master_id,
                [{"name": "Герой", "group": "герои"}, {"name": "Орк", "group": "враги"}],
                order_mode="grouped",
            )
            await session.commit()

        async with self.sessions() as session:
            with self.assertRaises(InvalidGameInput):
                await add_combatant(
                    session, self.session_id, self.master_id,
                    {"name": "гоблин"},
                )

    async def test_replace_order_keeps_current_combatant(self):
        async with self.sessions() as session:
            await start_combat(session, self.session_id, self.master_id, _COMBATANTS)
            await session.commit()

        async with self.sessions() as session:
            await next_turn(session, self.session_id, self.master_id)
            await session.commit()

        async with self.sessions() as session:
            tracker = await replace_order(
                session, self.session_id, self.master_id,
                [
                    {"name": "Гоблин", "initiative": 8},
                    {"name": "Орк", "initiative": 12},
                    {"name": "Герой", "initiative": 15},
                ],
            )
            await session.commit()

        self.assertEqual(tracker.current_index, 1)
        self.assertEqual(tracker.turn_order_json[1]["name"], "Орк")
        self.assertEqual(tracker.round_number, 1)

    async def test_replace_order_without_current_restarts_at_first(self):
        async with self.sessions() as session:
            await start_combat(session, self.session_id, self.master_id, _COMBATANTS)
            await session.commit()

        async with self.sessions() as session:
            tracker = await replace_order(
                session, self.session_id, self.master_id,
                [{"name": "Волк"}, {"name": "Гоблин"}],
            )
            await session.commit()

        self.assertEqual(tracker.current_index, 0)
        self.assertEqual(tracker.turn_order_json[0]["name"], "Волк")

    async def test_replace_order_denied_for_non_master(self):
        async with self.sessions() as session:
            await start_combat(session, self.session_id, self.master_id, _COMBATANTS)
            await session.commit()

        async with self.sessions() as session:
            with self.assertRaises(GameAccessDenied):
                await replace_order(
                    session, self.session_id, self.player_id,
                    [{"name": "Волк"}],
                )

    # ------------------------------------------------------------------ #
    #  Окна реакций
    # ------------------------------------------------------------------ #

    async def test_manual_reaction_opens_pending_window(self):
        async with self.sessions() as session:
            await start_combat(session, self.session_id, self.master_id, _COMBATANTS)
            await session.commit()

        async with self.sessions() as session:
            window = await open_reaction(
                session, self.session_id, self.master_id,
                ReactionWindowCreate(reactor="Герой", trigger="провоцирующая атака"),
            )
            await session.commit()

        self.assertEqual(window.status, "pending")
        self.assertIsNone(window.decided_at)
        self.assertEqual(window.mode, "manual")

    async def test_automatic_reaction_closes_immediately(self):
        async with self.sessions() as session:
            await start_combat(session, self.session_id, self.master_id, _COMBATANTS)
            await session.commit()

        async with self.sessions() as session:
            window = await open_reaction(
                session, self.session_id, self.master_id,
                ReactionWindowCreate(
                    reactor="Герой",
                    trigger="провоцирующая атака",
                    mode="automatic",
                    decision="контратака",
                ),
            )
            await session.commit()

        self.assertEqual(window.status, "resolved")
        self.assertEqual(window.decision, "контратака")
        self.assertIsNotNone(window.decided_at)

    async def test_reaction_requires_active_combat(self):
        async with self.sessions() as session:
            with self.assertRaises(GameStateConflict):
                await open_reaction(
                    session, self.session_id, self.master_id,
                    ReactionWindowCreate(reactor="Герой", trigger="атака"),
                )

    async def test_reaction_reactor_must_be_in_order(self):
        async with self.sessions() as session:
            await start_combat(session, self.session_id, self.master_id, _COMBATANTS)
            await session.commit()

        async with self.sessions() as session:
            with self.assertRaises(InvalidGameInput):
                await open_reaction(
                    session, self.session_id, self.master_id,
                    ReactionWindowCreate(reactor="Дракон", trigger="атака"),
                )

    async def test_reaction_denied_for_non_master(self):
        async with self.sessions() as session:
            await start_combat(session, self.session_id, self.master_id, _COMBATANTS)
            await session.commit()

        async with self.sessions() as session:
            with self.assertRaises(GameAccessDenied):
                await open_reaction(
                    session, self.session_id, self.player_id,
                    ReactionWindowCreate(reactor="Герой", trigger="атака"),
                )

    async def test_second_pending_reaction_conflicts(self):
        async with self.sessions() as session:
            await start_combat(session, self.session_id, self.master_id, _COMBATANTS)
            await session.commit()

        async with self.sessions() as session:
            await open_reaction(
                session, self.session_id, self.master_id,
                ReactionWindowCreate(reactor="Герой", trigger="атака"),
            )
            await session.commit()

        async with self.sessions() as session:
            with self.assertRaises(GameStateConflict):
                await open_reaction(
                    session, self.session_id, self.master_id,
                    ReactionWindowCreate(reactor="Орк", trigger="другая атака"),
                )

    async def test_pending_reaction_pauses_turn_advance(self):
        async with self.sessions() as session:
            await start_combat(session, self.session_id, self.master_id, _COMBATANTS)
            await session.commit()

        async with self.sessions() as session:
            await open_reaction(
                session, self.session_id, self.master_id,
                ReactionWindowCreate(reactor="Герой", trigger="атака"),
            )
            await session.commit()

        async with self.sessions() as session:
            with self.assertRaises(GameStateConflict):
                await next_turn(session, self.session_id, self.master_id)
            await session.rollback()

        async with self.sessions() as session:
            tracker = (
                await session.execute(
                    select(InitiativeTracker).where(
                        InitiativeTracker.session_id == self.session_id
                    )
                )
            ).scalar_one()

        self.assertEqual(tracker.current_index, 0)
        self.assertEqual(tracker.round_number, 1)

    async def test_decision_resumes_combat(self):
        async with self.sessions() as session:
            await start_combat(session, self.session_id, self.master_id, _COMBATANTS)
            await session.commit()

        async with self.sessions() as session:
            window = await open_reaction(
                session, self.session_id, self.master_id,
                ReactionWindowCreate(reactor="Герой", trigger="атака"),
            )
            await session.commit()
            window_id = window.id

        async with self.sessions() as session:
            decided = await decide_reaction(
                session, self.session_id, self.master_id, window_id,
                ReactionDecision(accepted=True, decision="парирование"),
            )
            await session.commit()

        self.assertEqual(decided.status, "resolved")

        async with self.sessions() as session:
            tracker = await next_turn(session, self.session_id, self.master_id)
            await session.commit()

        self.assertEqual(tracker.current_index, 1)

    async def test_declined_reaction_closes_window(self):
        async with self.sessions() as session:
            await start_combat(session, self.session_id, self.master_id, _COMBATANTS)
            await session.commit()

        async with self.sessions() as session:
            window = await open_reaction(
                session, self.session_id, self.master_id,
                ReactionWindowCreate(reactor="Орк", trigger="атака"),
            )
            await session.commit()
            window_id = window.id

        async with self.sessions() as session:
            decided = await decide_reaction(
                session, self.session_id, self.master_id, window_id,
                ReactionDecision(accepted=False),
            )
            await session.commit()

        self.assertEqual(decided.status, "declined")

    async def test_repeat_decision_conflicts(self):
        async with self.sessions() as session:
            await start_combat(session, self.session_id, self.master_id, _COMBATANTS)
            await session.commit()

        async with self.sessions() as session:
            window = await open_reaction(
                session, self.session_id, self.master_id,
                ReactionWindowCreate(reactor="Герой", trigger="атака"),
            )
            await session.commit()
            window_id = window.id

        async with self.sessions() as session:
            await decide_reaction(
                session, self.session_id, self.master_id, window_id,
                ReactionDecision(accepted=True),
            )
            await session.commit()

        async with self.sessions() as session:
            with self.assertRaises(GameStateConflict):
                await decide_reaction(
                    session, self.session_id, self.master_id, window_id,
                    ReactionDecision(accepted=False),
                )

    async def test_decision_denied_for_non_master(self):
        async with self.sessions() as session:
            await start_combat(session, self.session_id, self.master_id, _COMBATANTS)
            await session.commit()

        async with self.sessions() as session:
            window = await open_reaction(
                session, self.session_id, self.master_id,
                ReactionWindowCreate(reactor="Герой", trigger="атака"),
            )
            await session.commit()
            window_id = window.id

        async with self.sessions() as session:
            with self.assertRaises(GameAccessDenied):
                await decide_reaction(
                    session, self.session_id, self.player_id, window_id,
                    ReactionDecision(accepted=True),
                )

    async def test_decision_of_foreign_session_window_not_found(self):
        async with self.sessions() as session:
            await start_combat(session, self.session_id, self.master_id, _COMBATANTS)
            await session.commit()

        async with self.sessions() as session:
            window = await open_reaction(
                session, self.session_id, self.master_id,
                ReactionWindowCreate(reactor="Герой", trigger="атака"),
            )
            await session.commit()
            window_id = window.id

        async with self.sessions() as session:
            with self.assertRaises(GameSessionNotFound):
                await decide_reaction(
                    session, uuid4(), self.master_id, window_id,
                    ReactionDecision(accepted=True),
                )

    async def test_list_reactions_filters_by_status(self):
        async with self.sessions() as session:
            await start_combat(session, self.session_id, self.master_id, _COMBATANTS)
            await session.commit()

        async with self.sessions() as session:
            automatic = await open_reaction(
                session, self.session_id, self.master_id,
                ReactionWindowCreate(
                    reactor="Герой", trigger="атака",
                    mode="automatic", decision="уклонение",
                ),
            )
            manual = await open_reaction(
                session, self.session_id, self.master_id,
                ReactionWindowCreate(reactor="Орк", trigger="атака"),
            )
            await session.commit()
            automatic_id = automatic.id
            manual_id = manual.id

        async with self.sessions() as session:
            all_windows = await list_reactions(session, self.session_id, self.master_id)
            pending = await list_reactions(session, self.session_id, self.master_id, "pending")

        self.assertEqual({item.id for item in all_windows}, {automatic_id, manual_id})
        self.assertEqual([item.id for item in pending], [manual_id])

    async def test_list_reactions_denied_for_player(self):
        async with self.sessions() as session:
            with self.assertRaises(GameAccessDenied):
                await list_reactions(session, self.session_id, self.player_id)

    async def test_end_combat_cancels_pending_window(self):
        async with self.sessions() as session:
            await start_combat(session, self.session_id, self.master_id, _COMBATANTS)
            await session.commit()

        async with self.sessions() as session:
            window = await open_reaction(
                session, self.session_id, self.master_id,
                ReactionWindowCreate(reactor="Герой", trigger="атака"),
            )
            await session.commit()
            window_id = window.id

        async with self.sessions() as session:
            await end_combat(session, self.session_id, self.master_id)
            await session.commit()

        async with self.sessions() as session:
            stored = (
                await session.execute(
                    select(CombatReactionWindow).where(
                        CombatReactionWindow.id == window_id
                    )
                )
            ).scalar_one()

        self.assertEqual(stored.status, "cancelled")
        self.assertIsNotNone(stored.decided_at)

    async def test_combat_state_reports_order_mode_and_pending(self):
        async with self.sessions() as session:
            await start_combat(
                session, self.session_id, self.master_id,
                [{"name": "Герой", "group": "герои"}, {"name": "Орк", "group": "враги"}],
                order_mode="grouped",
            )
            await session.commit()

        async with self.sessions() as session:
            await open_reaction(
                session, self.session_id, self.master_id,
                ReactionWindowCreate(reactor="Герой", trigger="атака"),
            )
            await session.commit()

        async with self.sessions() as session:
            state = await get_combat_state(session, self.session_id, self.player_id)

        self.assertEqual(state["order_mode"], "grouped")
        self.assertEqual(state["pending_reaction"]["reactor"], "Герой")

    # ------------------------------------------------------------------ #
    #  Смена условий реакции (ТЗ §15.2, ПР-52)
    # ------------------------------------------------------------------ #

    async def test_update_pending_reaction_changes_trigger(self):
        """Мастер меняет действующее условие открытого окна реакции."""
        async with self.sessions() as session:
            await start_combat(session, self.session_id, self.master_id, _COMBATANTS)
            await session.commit()

        async with self.sessions() as session:
            window = await open_reaction(
                session, self.session_id, self.master_id,
                ReactionWindowCreate(reactor="Герой", trigger="провоцирующая атака"),
            )
            await session.commit()
            window_id = window.id

        async with self.sessions() as session:
            updated = await update_pending_reaction(
                session, self.session_id, self.master_id, window_id,
                ReactionConditionUpdate(trigger="угроза союзнику"),
            )
            await session.commit()

        self.assertEqual(updated.trigger, "угроза союзнику")
        self.assertEqual(updated.status, "pending")
        self.assertIsNone(updated.decided_at)

        async with self.sessions() as session:
            stored = (
                await session.execute(
                    select(CombatReactionWindow).where(CombatReactionWindow.id == window_id)
                )
            ).scalar_one()

        self.assertEqual(stored.trigger, "угроза союзнику")

    async def test_update_pending_reaction_denied_for_non_master(self):
        async with self.sessions() as session:
            await start_combat(session, self.session_id, self.master_id, _COMBATANTS)
            await session.commit()

        async with self.sessions() as session:
            window = await open_reaction(
                session, self.session_id, self.master_id,
                ReactionWindowCreate(reactor="Герой", trigger="атака"),
            )
            await session.commit()
            window_id = window.id

        async with self.sessions() as session:
            with self.assertRaises(GameAccessDenied):
                await update_pending_reaction(
                    session, self.session_id, self.player_id, window_id,
                    ReactionConditionUpdate(trigger="другая атака"),
                )

    async def test_update_pending_reaction_requires_open_window(self):
        """Условия меняются только у открытого окна: закрытое даёт конфликт."""
        async with self.sessions() as session:
            await start_combat(session, self.session_id, self.master_id, _COMBATANTS)
            await session.commit()

        async with self.sessions() as session:
            window = await open_reaction(
                session, self.session_id, self.master_id,
                ReactionWindowCreate(reactor="Герой", trigger="атака"),
            )
            await session.commit()
            window_id = window.id

        async with self.sessions() as session:
            await decide_reaction(
                session, self.session_id, self.master_id, window_id,
                ReactionDecision(accepted=True),
            )
            await session.commit()

        async with self.sessions() as session:
            with self.assertRaises(GameStateConflict):
                await update_pending_reaction(
                    session, self.session_id, self.master_id, window_id,
                    ReactionConditionUpdate(trigger="после решения"),
                )

    async def test_update_pending_reaction_does_not_duplicate_window(self):
        """Смена условия не плодит окна: повторная доставка команды после
        переподключения не приводит к двойному расходу (ТЗ §15.2, ПР-52)."""
        async with self.sessions() as session:
            await start_combat(session, self.session_id, self.master_id, _COMBATANTS)
            await session.commit()

        async with self.sessions() as session:
            window = await open_reaction(
                session, self.session_id, self.master_id,
                ReactionWindowCreate(reactor="Герой", trigger="атака"),
            )
            await session.commit()
            window_id = window.id

        # Повторная доставка той же команды смены условия (переподключение).
        async with self.sessions() as session:
            await update_pending_reaction(
                session, self.session_id, self.master_id, window_id,
                ReactionConditionUpdate(trigger="новая атака"),
            )
            await session.commit()

        async with self.sessions() as session:
            await update_pending_reaction(
                session, self.session_id, self.master_id, window_id,
                ReactionConditionUpdate(trigger="ещё новая атака"),
            )
            await session.commit()

        async with self.sessions() as session:
            windows = (
                await session.execute(select(CombatReactionWindow))
            ).scalars().all()

        self.assertEqual(len(windows), 1)

        async with self.sessions() as session:
            stored = (
                await session.execute(
                    select(CombatReactionWindow).where(CombatReactionWindow.id == window_id)
                )
            ).scalar_one()

        self.assertEqual(stored.trigger, "ещё новая атака")
        self.assertEqual(stored.status, "pending")

    async def test_reaction_can_be_reopened_after_decline(self):
        """Передача команды после отказа: окно открывается заново (ТЗ §15.2, ПР-52)."""
        async with self.sessions() as session:
            await start_combat(session, self.session_id, self.master_id, _COMBATANTS)
            await session.commit()

        async with self.sessions() as session:
            window = await open_reaction(
                session, self.session_id, self.master_id,
                ReactionWindowCreate(reactor="Орк", trigger="атака"),
            )
            await session.commit()
            window_id = window.id

        async with self.sessions() as session:
            await decide_reaction(
                session, self.session_id, self.master_id, window_id,
                ReactionDecision(accepted=False),
            )
            await session.commit()

        # После отказа действие не приостановлено: новая команда доставляется.
        async with self.sessions() as session:
            reopened = await open_reaction(
                session, self.session_id, self.master_id,
                ReactionWindowCreate(reactor="Орк", trigger="повторная атака"),
            )
            await session.commit()

        self.assertEqual(reopened.status, "pending")
        self.assertNotEqual(reopened.id, window_id)

    # ------------------------------------------------------------------ #
    #  Границы схемы
    # ------------------------------------------------------------------ #

    async def test_scheme_blocks_second_pending_window(self):
        """Частичный уникальный индекс держит один pending на сессию."""
        async with self.sessions() as session:
            await start_combat(session, self.session_id, self.master_id, _COMBATANTS)
            await session.commit()

        async with self.sessions() as session:
            await open_reaction(
                session, self.session_id, self.master_id,
                ReactionWindowCreate(reactor="Герой", trigger="атака"),
            )
            await session.commit()

        with self.assertRaises(IntegrityError):
            async with self.sessions.begin() as session:
                await session.execute(
                    text(
                        "INSERT INTO combat_reaction_windows "
                        "(id, session_id, reactor, trigger, mode, status) "
                        "VALUES (:id, :session, 'Орк', 'атака', 'manual', 'pending')"
                    ),
                    {"id": uuid4(), "session": self.session_id},
                )

    async def test_scheme_rejects_pending_automatic_window(self):
        with self.assertRaises(IntegrityError):
            async with self.sessions.begin() as session:
                await session.execute(
                    text(
                        "INSERT INTO combat_reaction_windows "
                        "(id, session_id, reactor, trigger, mode, status) "
                        "VALUES (:id, :session, 'Орк', 'атака', 'automatic', 'pending')"
                    ),
                    {"id": uuid4(), "session": self.session_id},
                )

    async def test_scheme_rejects_unknown_order_mode(self):
        with self.assertRaises(IntegrityError):
            async with self.sessions.begin() as session:
                await session.execute(
                    text(
                        "INSERT INTO initiative_tracker "
                        "(session_id, turn_order_json, order_mode, current_index, round_number, is_active) "
                        "VALUES (:session, '[]'::jsonb, 'random', 0, 1, true)"
                    ),
                    {"session": self.session_id},
                )

    async def test_scheme_rejects_unknown_reaction_status(self):
        with self.assertRaises(IntegrityError):
            async with self.sessions.begin() as session:
                await session.execute(
                    text(
                        "INSERT INTO combat_reaction_windows "
                        "(id, session_id, reactor, trigger, mode, status) "
                        "VALUES (:id, :session, 'Орк', 'атака', 'manual', 'unknown')"
                    ),
                    {"id": uuid4(), "session": self.session_id},
                )