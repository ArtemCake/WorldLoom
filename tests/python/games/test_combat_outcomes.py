# tests/python/games/test_combat_outcomes.py

"""Исходы стороны, завершающие бой по правилам (ТЗ §6.4, ПР-17).

Проверяет, что исход стороны (нейтрализация, сдача, побег) заявляется только
во время боя и только для стороны из очереди, решает его мастер:
подтверждение применяет исход и завершает бой (снимая очередь и неоткрытые
окна реакций), отказ оставляет бой идущим, отмена доступна заявителю или
мастеру. Отдельно проверяется защита схемы: неизвестный код исхода,
неизвестное состояние и второй pending на сессию.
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
    GameStateConflict,
    InvalidGameInput,
)
from backend.app.modules.games.models.combat import CombatOutcome, CombatReactionWindow
from backend.app.modules.games.models.lobby import (
    Game,
    InitiativeTracker,
    Party,
    Session as GameSession,
)
from backend.app.modules.games.schemas.combat import (
    CombatOutcomeCreate,
    CombatOutcomeDecision,
    ReactionWindowCreate,
)
from backend.app.modules.games.services.combat_outcome_service import (
    cancel_outcome,
    create_outcome,
    decide_outcome,
    get_outcome,
    list_outcomes,
)
from backend.app.modules.games.services.initiative_service import end_combat, start_combat
from backend.app.modules.games.services.reaction_service import open_reaction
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

_PROPOSED = [
    {"name": "Гоблин", "initiative": 8},
    {"name": "Герой", "initiative": 15},
    {"name": "Орк", "initiative": 12},
]


class CombatOutcomesTests(PostgresTestCase):
    """Исходы сторон, завершающие бой по правилам, на PostgreSQL."""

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

        self.schema = f"wl_outcomes_{uuid4().hex}"
        self.master_id = uuid4()
        self.player_id = uuid4()
        self.other_player_id = uuid4()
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
            await self._user(connection, self.other_player_id)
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
            for user_id in (self.player_id, self.other_player_id):
                await connection.execute(
                    insert(_PARTIES).values(
                        id=user_id,
                        game_id=self.game_id,
                        user_id=user_id,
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

    async def _start_combat(self, combatants=None, **kwargs) -> None:
        async with self.sessions() as session:
            await start_combat(session, self.session_id, self.master_id, combatants or _PROPOSED, **kwargs)
            await session.commit()

    async def _create(self, actor_id=None, **kwargs) -> CombatOutcome:
        async with self.sessions() as session:
            outcome = await create_outcome(
                session,
                self.session_id,
                actor_id or self.player_id,
                CombatOutcomeCreate(**kwargs),
            )
            await session.commit()
            return outcome

    async def _trackers(self) -> list[InitiativeTracker]:
        async with self.sessions() as session:
            rows = (
                await session.execute(
                    select(InitiativeTracker).where(InitiativeTracker.session_id == self.session_id)
                )
            ).scalars().all()
            return list(rows)

    async def _pending_reactions(self) -> list[CombatReactionWindow]:
        async with self.sessions() as session:
            rows = (
                await session.execute(
                    select(CombatReactionWindow).where(
                        CombatReactionWindow.session_id == self.session_id,
                        CombatReactionWindow.status == "pending",
                    )
                )
            ).scalars().all()
            return list(rows)

    # ------------------------------------------------------------------ #
    #  Заявление исхода стороны
    # ------------------------------------------------------------------ #

    async def test_outcome_starts_pending(self):
        """Исход стороны фиксирует сторону и причину и ждёт мастера."""
        await self._start_combat()
        outcome = await self._create(
            side_key="Орк", outcome_code="surrender", note="Орк бросает оружие"
        )

        self.assertEqual(outcome.status, "pending")
        self.assertEqual(outcome.side_key, "Орк")
        self.assertEqual(outcome.outcome_code, "surrender")
        self.assertEqual(outcome.note, "Орк бросает оружие")
        self.assertEqual(outcome.created_by, self.player_id)

    async def test_outcome_by_side_group(self):
        """Стороной может быть группа очереди, а не только участник."""
        await self._start_combat(
            [{"name": "Гоблин", "group": "враги"}, {"name": "Герой", "group": "герои"}],
            order_mode="grouped",
        )

        async with self.sessions() as session:
            outcome = await create_outcome(
                session,
                self.session_id,
                self.player_id,
                CombatOutcomeCreate(side_key="враги", outcome_code="fled"),
            )
            await session.commit()

        self.assertEqual(outcome.side_key, "враги")
        self.assertEqual(outcome.outcome_code, "fled")

    async def test_outcome_requires_running_combat(self):
        with self.assertRaises(GameStateConflict):
            await self._create(side_key="Орк", outcome_code="neutralized")

    async def test_outcome_requires_active_session(self):
        await self._start_combat()

        async with self.sessions.begin() as session:
            await session.execute(
                text("UPDATE sessions SET is_active = false WHERE id = :session"),
                {"session": self.session_id},
            )

        with self.assertRaises(GameStateConflict):
            await self._create(side_key="Орк", outcome_code="neutralized")

    async def test_outcome_side_must_be_in_order(self):
        await self._start_combat()

        with self.assertRaises(InvalidGameInput):
            await self._create(side_key="Дракон", outcome_code="neutralized")

    async def test_outcome_side_cannot_be_blank(self):
        await self._start_combat()

        with self.assertRaises(InvalidGameInput):
            await self._create(side_key="   ", outcome_code="neutralized")

    async def test_second_pending_outcome_is_rejected(self):
        await self._start_combat()
        await self._create(side_key="Орк", outcome_code="surrender")

        with self.assertRaises(GameStateConflict):
            await self._create(side_key="Гоблин", outcome_code="fled")

    async def test_stranger_cannot_read_outcomes(self):
        await self._start_combat()
        outcome = await self._create(side_key="Орк", outcome_code="surrender")

        with self.assertRaises(GameAccessDenied):
            async with self.sessions() as session:
                await get_outcome(session, self.session_id, outcome.id, self.stranger_id)

        with self.assertRaises(GameAccessDenied):
            async with self.sessions() as session:
                await list_outcomes(session, self.session_id, self.stranger_id)

    async def test_outcome_of_other_session_is_not_found(self):
        await self._start_combat()
        outcome = await self._create(side_key="Орк", outcome_code="surrender")
        other_session_id = uuid4()

        async with self.sessions.begin() as session:
            await session.execute(
                insert(_SESSIONS).values(
                    id=other_session_id,
                    game_id=self.game_id,
                    title="Другая сессия",
                    is_active=True,
                )
            )

        with self.assertRaises(GameNotFound):
            async with self.sessions() as session:
                await get_outcome(session, other_session_id, outcome.id, self.master_id)

    async def test_list_outcomes_filters_by_status(self):
        await self._start_combat()
        outcome = await self._create(side_key="Орк", outcome_code="surrender")

        async with self.sessions() as session:
            await decide_outcome(
                session, self.session_id, self.master_id, outcome.id,
                CombatOutcomeDecision(accepted=False),
            )
            await session.commit()

        async with self.sessions() as session:
            declined = await list_outcomes(session, self.session_id, self.master_id, "declined")
            pending = await list_outcomes(session, self.session_id, self.master_id, "pending")

        self.assertEqual([item.id for item in declined], [outcome.id])
        self.assertEqual(pending, [])

    async def test_unknown_status_filter_is_rejected(self):
        with self.assertRaises(InvalidGameInput):
            async with self.sessions() as session:
                await list_outcomes(session, self.session_id, self.master_id, "unknown")

    # ------------------------------------------------------------------ #
    #  Решение мастера
    # ------------------------------------------------------------------ #

    async def test_player_cannot_decide_outcome(self):
        await self._start_combat()
        outcome = await self._create(side_key="Орк", outcome_code="surrender")

        with self.assertRaises(GameAccessDenied):
            async with self.sessions() as session:
                await decide_outcome(
                    session, self.session_id, self.player_id, outcome.id,
                    CombatOutcomeDecision(accepted=True),
                )

    async def test_decline_keeps_combat_running(self):
        await self._start_combat()
        outcome = await self._create(side_key="Орк", outcome_code="surrender")

        async with self.sessions() as session:
            decided = await decide_outcome(
                session, self.session_id, self.master_id, outcome.id,
                CombatOutcomeDecision(accepted=False),
            )
            await session.commit()

        self.assertEqual(decided.status, "declined")
        self.assertEqual(decided.decided_by, self.master_id)
        self.assertIsNotNone(decided.decided_at)
        self.assertEqual(len(await self._trackers()), 1)

    async def test_accept_ends_combat(self):
        """Подтверждённый исход стороны завершает бой."""
        await self._start_combat()
        outcome = await self._create(side_key="Орк", outcome_code="fled")

        async with self.sessions() as session:
            decided = await decide_outcome(
                session, self.session_id, self.master_id, outcome.id,
                CombatOutcomeDecision(accepted=True),
            )
            await session.commit()

        self.assertEqual(decided.status, "applied")
        self.assertEqual(decided.decided_by, self.master_id)
        self.assertIsNotNone(decided.decided_at)
        self.assertEqual(await self._trackers(), [])

    async def test_accept_cancels_pending_reactions(self):
        """Завершение боя по исходу не оставляет действие приостановленным."""
        await self._start_combat()
        outcome = await self._create(side_key="Орк", outcome_code="surrender")

        async with self.sessions() as session:
            await open_reaction(
                session,
                self.session_id,
                self.master_id,
                ReactionWindowCreate(reactor="Герой", trigger="Удар орка", mode="manual"),
            )
            await session.commit()

        self.assertEqual(len(await self._pending_reactions()), 1)

        async with self.sessions() as session:
            await decide_outcome(
                session, self.session_id, self.master_id, outcome.id,
                CombatOutcomeDecision(accepted=True),
            )
            await session.commit()

        self.assertEqual(await self._pending_reactions(), [])
        self.assertEqual(await self._trackers(), [])

    async def test_accept_rejected_when_combat_already_ended(self):
        await self._start_combat()
        outcome = await self._create(side_key="Орк", outcome_code="surrender")

        async with self.sessions() as session:
            await end_combat(session, self.session_id, self.master_id)
            await session.commit()

        with self.assertRaises(GameStateConflict):
            async with self.sessions() as session:
                await decide_outcome(
                    session, self.session_id, self.master_id, outcome.id,
                    CombatOutcomeDecision(accepted=True),
                )

        async with self.sessions() as session:
            outcome = await get_outcome(session, self.session_id, outcome.id, self.master_id)
            self.assertEqual(outcome.status, "pending")

    async def test_decide_twice_is_rejected(self):
        await self._start_combat()
        outcome = await self._create(side_key="Орк", outcome_code="surrender")

        async with self.sessions() as session:
            await decide_outcome(
                session, self.session_id, self.master_id, outcome.id,
                CombatOutcomeDecision(accepted=False),
            )
            await session.commit()

        with self.assertRaises(GameStateConflict):
            async with self.sessions() as session:
                await decide_outcome(
                    session, self.session_id, self.master_id, outcome.id,
                    CombatOutcomeDecision(accepted=True),
                )

    # ------------------------------------------------------------------ #
    #  Отмена исхода
    # ------------------------------------------------------------------ #

    async def test_cancel_by_creator(self):
        await self._start_combat()
        outcome = await self._create(side_key="Орк", outcome_code="surrender")

        async with self.sessions() as session:
            await cancel_outcome(session, self.session_id, self.player_id, outcome.id)
            await session.commit()

        async with self.sessions() as session:
            outcome = await get_outcome(session, self.session_id, outcome.id, self.master_id)

        self.assertEqual(outcome.status, "cancelled")
        self.assertEqual(outcome.decided_by, self.player_id)
        self.assertIsNotNone(outcome.decided_at)
        self.assertEqual(len(await self._trackers()), 1)

    async def test_cancel_by_other_player_is_denied(self):
        await self._start_combat()
        outcome = await self._create(side_key="Орк", outcome_code="surrender")

        with self.assertRaises(GameAccessDenied):
            async with self.sessions() as session:
                await cancel_outcome(session, self.session_id, self.other_player_id, outcome.id)

    async def test_cancel_by_master_is_allowed(self):
        await self._start_combat()
        outcome = await self._create(side_key="Орк", outcome_code="surrender")

        async with self.sessions() as session:
            await cancel_outcome(session, self.session_id, self.master_id, outcome.id)
            await session.commit()

        async with self.sessions() as session:
            outcome = await get_outcome(session, self.session_id, outcome.id, self.master_id)
            self.assertEqual(outcome.status, "cancelled")

    async def test_cancel_after_decision_is_rejected(self):
        await self._start_combat()
        outcome = await self._create(side_key="Орк", outcome_code="surrender")

        async with self.sessions() as session:
            await decide_outcome(
                session, self.session_id, self.master_id, outcome.id,
                CombatOutcomeDecision(accepted=False),
            )
            await session.commit()

        with self.assertRaises(GameStateConflict):
            async with self.sessions() as session:
                await cancel_outcome(session, self.session_id, self.master_id, outcome.id)

    # ------------------------------------------------------------------ #
    #  Защита схемы
    # ------------------------------------------------------------------ #

    async def test_scheme_rejects_unknown_outcome_code(self):
        with self.assertRaises(IntegrityError):
            async with self.sessions.begin() as session:
                await session.execute(
                    text(
                        "INSERT INTO combat_outcomes (id, session_id, side_key, outcome_code, status) "
                        "VALUES (:id, :session, 'Орк', 'draw', 'pending')"
                    ),
                    {"id": uuid4(), "session": self.session_id},
                )

    async def test_scheme_rejects_unknown_status(self):
        with self.assertRaises(IntegrityError):
            async with self.sessions.begin() as session:
                await session.execute(
                    text(
                        "INSERT INTO combat_outcomes (id, session_id, side_key, outcome_code, status) "
                        "VALUES (:id, :session, 'Орк', 'surrender', 'unknown')"
                    ),
                    {"id": uuid4(), "session": self.session_id},
                )

    async def test_scheme_rejects_pending_with_decision(self):
        with self.assertRaises(IntegrityError):
            async with self.sessions.begin() as session:
                await session.execute(
                    text(
                        "INSERT INTO combat_outcomes (id, session_id, side_key, outcome_code, status, decided_at) "
                        "VALUES (:id, :session, 'Орк', 'surrender', 'pending', now())"
                    ),
                    {"id": uuid4(), "session": self.session_id},
                )

    async def test_scheme_rejects_second_pending_outcome(self):
        await self._start_combat()
        await self._create(side_key="Орк", outcome_code="surrender")

        with self.assertRaises(IntegrityError):
            async with self.sessions.begin() as session:
                await session.execute(
                    text(
                        "INSERT INTO combat_outcomes (id, session_id, side_key, outcome_code, status) "
                        "VALUES (:id, :session, 'Гоблин', 'fled', 'pending')"
                    ),
                    {"id": uuid4(), "session": self.session_id},
                )
