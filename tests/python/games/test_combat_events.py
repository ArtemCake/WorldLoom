# tests/python/games/test_combat_events.py

"""События правил, запускающие бой (ТЗ §6.4, ПР-17).

Проверяет, что событие правил (нападение, обнаружение после провала
скрытности) фиксирует причину и ждёт решения мастера: подтверждение состава
запускает очередь ходов, отказ закрывает событие, чужие и повторные решения
не проходят. Отдельно проверяется защита схемы: неизвестный код события,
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
from backend.app.modules.games.models.combat import CombatEvent
from backend.app.modules.games.models.lobby import (
    Game,
    InitiativeTracker,
    Party,
    Session as GameSession,
)
from backend.app.modules.games.schemas.combat import (
    CombatEventCreate,
    CombatEventDecision,
)
from backend.app.modules.games.services.combat_event_service import (
    cancel_event,
    create_event,
    decide_event,
    get_event,
    list_events,
)
from backend.app.modules.games.services.initiative_service import start_combat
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
_EVENTS = CombatEvent.__table__

_PROPOSED = [
    {"name": "Гоблин", "initiative": 8},
    {"name": "Герой", "initiative": 15},
    {"name": "Орк", "initiative": 12},
]


class CombatEventsTests(PostgresTestCase):
    """События правил, запускающие бой, на PostgreSQL."""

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

        self.schema = f"wl_events_{uuid4().hex}"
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

    async def _create(self, actor_id=None, **kwargs) -> CombatEvent:
        async with self.sessions() as session:
            event = await create_event(
                session,
                self.session_id,
                actor_id or self.player_id,
                CombatEventCreate(**kwargs),
            )
            await session.commit()
            return event

    async def _trackers(self) -> list[InitiativeTracker]:
        async with self.sessions() as session:
            rows = (
                await session.execute(
                    select(InitiativeTracker).where(InitiativeTracker.session_id == self.session_id)
                )
            ).scalars().all()
            return list(rows)

    # ------------------------------------------------------------------ #
    #  Заявление события правил
    # ------------------------------------------------------------------ #

    async def test_event_starts_pending(self):
        """Событие фиксирует причину и ждёт подтверждения мастера."""
        event = await self._create(event_code="attack", note="Засада у брода")

        self.assertEqual(event.status, "pending")
        self.assertEqual(event.event_code, "attack")
        self.assertEqual(event.created_by, self.player_id)
        self.assertEqual(event.note, "Засада у брода")

    async def test_event_stores_proposed_order(self):
        event = await self._create(event_code="stealth_failed", proposed_order=_PROPOSED)

        self.assertEqual(event.proposed_order, _PROPOSED)

    async def test_event_requires_active_session(self):
        async with self.sessions.begin() as session:
            await session.execute(
                text("UPDATE sessions SET is_active = false WHERE id = :session"),
                {"session": self.session_id},
            )

        with self.assertRaises(GameStateConflict):
            await self._create(event_code="attack")

    async def test_event_rejects_while_combat_runs(self):
        async with self.sessions() as session:
            await start_combat(session, self.session_id, self.master_id, _PROPOSED)
            await session.commit()

        with self.assertRaises(GameStateConflict):
            await self._create(event_code="attack")

    async def test_second_pending_event_is_rejected(self):
        await self._create(event_code="attack")

        with self.assertRaises(GameStateConflict):
            await self._create(event_code="stealth_failed")

    async def test_stranger_cannot_read_events(self):
        event = await self._create(event_code="attack")

        with self.assertRaises(GameAccessDenied):
            async with self.sessions() as session:
                await get_event(session, self.session_id, event.id, self.stranger_id)

        with self.assertRaises(GameAccessDenied):
            async with self.sessions() as session:
                await list_events(session, self.session_id, self.stranger_id)

    async def test_event_of_other_session_is_not_found(self):
        event = await self._create(event_code="attack")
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
                await get_event(session, other_session_id, event.id, self.master_id)

    async def test_list_events_filters_by_status(self):
        event = await self._create(event_code="attack")

        async with self.sessions() as session:
            await decide_event(
                session, self.session_id, self.master_id, event.id,
                CombatEventDecision(accepted=False),
            )
            await session.commit()

        async with self.sessions() as session:
            declined = await list_events(session, self.session_id, self.master_id, "declined")
            pending = await list_events(session, self.session_id, self.master_id, "pending")

        self.assertEqual([item.id for item in declined], [event.id])
        self.assertEqual(pending, [])

    async def test_unknown_status_filter_is_rejected(self):
        with self.assertRaises(InvalidGameInput):
            async with self.sessions() as session:
                await list_events(session, self.session_id, self.master_id, "unknown")

    # ------------------------------------------------------------------ #
    #  Решение мастера
    # ------------------------------------------------------------------ #

    async def test_player_cannot_decide_event(self):
        event = await self._create(event_code="attack")

        with self.assertRaises(GameAccessDenied):
            async with self.sessions() as session:
                await decide_event(
                    session, self.session_id, self.player_id, event.id,
                    CombatEventDecision(accepted=True, combatants=_PROPOSED),
                )

    async def test_decline_closes_event_without_combat(self):
        event = await self._create(event_code="attack")

        async with self.sessions() as session:
            decided = await decide_event(
                session, self.session_id, self.master_id, event.id,
                CombatEventDecision(accepted=False),
            )
            await session.commit()

        self.assertEqual(decided.status, "declined")
        self.assertEqual(decided.decided_by, self.master_id)
        self.assertIsNotNone(decided.decided_at)
        self.assertEqual(await self._trackers(), [])

    async def test_confirm_starts_combat_with_proposed_order(self):
        """Подтверждённое событие запускает бой составом, который предложил заявитель."""
        event = await self._create(event_code="attack", proposed_order=_PROPOSED)

        async with self.sessions() as session:
            decided = await decide_event(
                session, self.session_id, self.master_id, event.id,
                CombatEventDecision(accepted=True),
            )
            await session.commit()

        self.assertEqual(decided.status, "started")
        self.assertEqual(decided.decided_by, self.master_id)

        trackers = await self._trackers()
        self.assertEqual(len(trackers), 1)
        self.assertEqual([item["name"] for item in trackers[0].turn_order_json], ["Гоблин", "Герой", "Орк"])
        self.assertEqual(trackers[0].current_index, 0)
        self.assertEqual(trackers[0].round_number, 1)

    async def test_confirm_without_composition_is_rejected(self):
        event = await self._create(event_code="attack")

        with self.assertRaises(InvalidGameInput):
            async with self.sessions() as session:
                await decide_event(
                    session, self.session_id, self.master_id, event.id,
                    CombatEventDecision(accepted=True),
                )

        self.assertEqual(await self._trackers(), [])

        async with self.sessions() as session:
            event = await get_event(session, self.session_id, event.id, self.master_id)
            self.assertEqual(event.status, "pending")

    async def test_master_composition_overrides_proposed(self):
        event = await self._create(event_code="attack", proposed_order=_PROPOSED)
        master_order = [{"name": "Орк", "initiative": 12}, {"name": "Герой", "initiative": 15}]

        async with self.sessions() as session:
            await decide_event(
                session, self.session_id, self.master_id, event.id,
                CombatEventDecision(accepted=True, combatants=master_order),
            )
            await session.commit()

        trackers = await self._trackers()
        self.assertEqual([item["name"] for item in trackers[0].turn_order_json], ["Орк", "Герой"])

    async def test_confirm_uses_event_order_sort(self):
        event = await self._create(
            event_code="stealth_failed",
            proposed_order=_PROPOSED,
            order_sort="initiative",
        )

        async with self.sessions() as session:
            await decide_event(
                session, self.session_id, self.master_id, event.id,
                CombatEventDecision(accepted=True),
            )
            await session.commit()

        trackers = await self._trackers()
        self.assertEqual([item["name"] for item in trackers[0].turn_order_json], ["Герой", "Орк", "Гоблин"])

    async def test_confirm_uses_event_round_duration(self):
        event = await self._create(
            event_code="attack",
            proposed_order=_PROPOSED,
            round_duration_seconds=60,
        )

        async with self.sessions() as session:
            await decide_event(
                session, self.session_id, self.master_id, event.id,
                CombatEventDecision(accepted=True),
            )
            await session.commit()

        trackers = await self._trackers()
        self.assertEqual(trackers[0].round_duration_seconds, 60)

    async def test_confirm_rejected_when_combat_already_runs(self):
        event = await self._create(event_code="attack", proposed_order=_PROPOSED)

        async with self.sessions() as session:
            await start_combat(session, self.session_id, self.master_id, _PROPOSED)
            await session.commit()

        with self.assertRaises(GameStateConflict):
            async with self.sessions() as session:
                await decide_event(
                    session, self.session_id, self.master_id, event.id,
                    CombatEventDecision(accepted=True),
                )

    async def test_decide_twice_is_rejected(self):
        event = await self._create(event_code="attack", proposed_order=_PROPOSED)

        async with self.sessions() as session:
            await decide_event(
                session, self.session_id, self.master_id, event.id,
                CombatEventDecision(accepted=True),
            )
            await session.commit()

        with self.assertRaises(GameStateConflict):
            async with self.sessions() as session:
                await decide_event(
                    session, self.session_id, self.master_id, event.id,
                    CombatEventDecision(accepted=False),
                )

    # ------------------------------------------------------------------ #
    #  Отмена события
    # ------------------------------------------------------------------ #

    async def test_cancel_by_creator(self):
        event = await self._create(event_code="attack")

        async with self.sessions() as session:
            await cancel_event(session, self.session_id, self.player_id, event.id)
            await session.commit()

        async with self.sessions() as session:
            event = await get_event(session, self.session_id, event.id, self.master_id)

        self.assertEqual(event.status, "cancelled")
        self.assertEqual(event.decided_by, self.player_id)
        self.assertIsNotNone(event.decided_at)

    async def test_cancel_by_other_player_is_denied(self):
        event = await self._create(event_code="attack")

        with self.assertRaises(GameAccessDenied):
            async with self.sessions() as session:
                await cancel_event(session, self.session_id, self.other_player_id, event.id)

    async def test_cancel_by_master_is_allowed(self):
        event = await self._create(event_code="attack")

        async with self.sessions() as session:
            await cancel_event(session, self.session_id, self.master_id, event.id)
            await session.commit()

        async with self.sessions() as session:
            event = await get_event(session, self.session_id, event.id, self.master_id)
            self.assertEqual(event.status, "cancelled")

    async def test_cancel_after_decision_is_rejected(self):
        event = await self._create(event_code="attack")

        async with self.sessions() as session:
            await decide_event(
                session, self.session_id, self.master_id, event.id,
                CombatEventDecision(accepted=False),
            )
            await session.commit()

        with self.assertRaises(GameStateConflict):
            async with self.sessions() as session:
                await cancel_event(session, self.session_id, self.master_id, event.id)

    # ------------------------------------------------------------------ #
    #  Защита схемы
    # ------------------------------------------------------------------ #

    async def test_scheme_rejects_unknown_event_code(self):
        with self.assertRaises(IntegrityError):
            async with self.sessions.begin() as session:
                await session.execute(
                    text(
                        "INSERT INTO combat_events (id, session_id, event_code, status) "
                        "VALUES (:id, :session, 'parley', 'pending')"
                    ),
                    {"id": uuid4(), "session": self.session_id},
                )

    async def test_scheme_rejects_unknown_status(self):
        with self.assertRaises(IntegrityError):
            async with self.sessions.begin() as session:
                await session.execute(
                    text(
                        "INSERT INTO combat_events (id, session_id, event_code, status) "
                        "VALUES (:id, :session, 'attack', 'unknown')"
                    ),
                    {"id": uuid4(), "session": self.session_id},
                )

    async def test_scheme_rejects_pending_with_decision(self):
        with self.assertRaises(IntegrityError):
            async with self.sessions.begin() as session:
                await session.execute(
                    text(
                        "INSERT INTO combat_events (id, session_id, event_code, status, decided_at) "
                        "VALUES (:id, :session, 'attack', 'pending', now())"
                    ),
                    {"id": uuid4(), "session": self.session_id},
                )

    async def test_scheme_rejects_second_pending_event(self):
        await self._create(event_code="attack")

        with self.assertRaises(IntegrityError):
            async with self.sessions.begin() as session:
                await session.execute(
                    text(
                        "INSERT INTO combat_events (id, session_id, event_code, status) "
                        "VALUES (:id, :session, 'stealth_failed', 'pending')"
                    ),
                    {"id": uuid4(), "session": self.session_id},
                )
