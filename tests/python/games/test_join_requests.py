# tests/python/games/test_join_requests.py

"""ПР-09: публичная заявка на вступление, которую подтверждает мастер (ТЗ §5).

ТЗ разделяет два пути в игру: «приглашения адресные и по ссылке; принятое
приглашение даёт вступление, публичную заявку подтверждает мастер, допуск
персонажа проводится отдельно». Приглашение проверено в
`test_lobby_invite.py`; здесь проверяется вторая половина.

Сценарии:

* заявку подаёт игрок, она остаётся неоткрытой до решения мастера;
* подтверждение мастера даёт вступление, отказ — нет; допуск персонажа
  не выполняется (лист не создаётся);
* отзыв заявки доступен игроку до решения, повторная подача после отказа
  возможна;
* дубликаты неоткрытых заявок запрещены схемой, а не только сервисом;
* игра «по приглашению» и закрытая игра заявку не принимают;
* banned-игрок не может подать заявку и не может быть допущен по заявке;
* список заявок и решение принадлежат только мастеру.
"""

from __future__ import annotations

import os
import unittest
from uuid import UUID, uuid4

from sqlalchemy import select, text
from sqlalchemy.engine import make_url
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.pool import NullPool

from backend.app.infrastructure.database.model_registry import configure_models

configure_models()

from backend.app.modules.games import errors
from backend.app.modules.game_systems.models.system_versions import GameSystemMechanicVersion
from backend.app.modules.game_systems.rules.mechanic_codec import profile_to_mechanic
from backend.app.modules.game_systems.schemas.game_rules import RulesProfile
from backend.app.modules.games.models.lobby import Game, GameJoinRequest, Party
from backend.app.modules.games.schemas.lobby import GameCreate, JoinRequestCreate
from backend.app.modules.games.services import lobby_service
from tests.python.rules.pg_support import (
    USER_INSERT_SQL,
    PostgresTestCase,
    apply_migrations,
    require_connection,
    system_values,
    user_values,
)

GAMES = Game.__table__
PARTY = Party.__table__
REQUESTS = GameJoinRequest.__table__
VERSIONS = GameSystemMechanicVersion.__table__

#: Минимальный числовой профиль выпуска: проверка не про расчёты, а про привязку игры к выпуску.
_PROFILE = {
    "schema_version": 4,
    "calculations": {
        "attributes": {"level": {"label": "Уровень", "min_value": 1, "max_value": 20}},
        "derived": {},
    },
    "initial_attributes": {"level": 1},
    "resources": {},
}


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


class JoinRequestTests(PostgresTestCase):
    """Заявка на вступление: права игрока, решение мастера, границы схемы."""

    async def asyncSetUp(self):
        url = database_url()
        await require_connection(url)

        self.schema = f"wl_p09j_{uuid4().hex}"
        self.master_id = uuid4()
        self.player_id = uuid4()
        self.stranger_id = uuid4()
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
            connect_args={"server_settings": {
                "search_path": self.schema,
                "lock_timeout": "5000",
                "statement_timeout": "10000",
            }},
        )
        self.sessions = async_sessionmaker(self.engine, expire_on_commit=False)

        async with self.engine.begin() as connection:
            await connection.run_sync(apply_migrations)

            for identifier in (self.master_id, self.player_id, self.stranger_id):
                await connection.execute(USER_INSERT_SQL, user_values(identifier))

    async def cleanup_database(self):
        if self.engine is not None:
            await self.engine.dispose()
        try:
            async with self.admin_engine.begin() as connection:
                await connection.execute(text(f'DROP SCHEMA IF EXISTS "{self.schema}" CASCADE'))
        finally:
            await self.admin_engine.dispose()

    # ─── инфраструктура ─────────────────────────────

    async def create_game(self, *, privacy: str = "public", status: str = "active") -> uuid4:
        """Создать игру с собственной системой."""
        game_id = uuid4()

        async with self.sessions.begin() as session:
            system_id = uuid4()
            values = system_values(system_id)
            await session.execute(
                text(
                    "INSERT INTO game_systems (id, name, slug, rules_engine_version, is_active) "
                    "VALUES (:id, :name, :slug, '1.0', true)"
                ),
                values,
            )
            await session.execute(
                text(
                    "INSERT INTO games (id, master_id, system_id, rules_version_id, "
                    "title, status, campaign_format, privacy_level, "
                    "is_homebrew_allowed, next_map_number) "
                    "VALUES (:id, :master, :sys, NULL, :title, :status, :camp, :priv, :hb, :nm)"
                ),
                {
                    "id": game_id,
                    "master": self.master_id,
                    "sys": system_id,
                    "title": f"Игра {uuid4().hex[:8]}",
                    "status": status,
                    "camp": "campaign",
                    "priv": privacy,
                    "hb": False,
                    "nm": 1,
                },
            )

        return game_id

    async def call(self, operation, *args, **kwargs):
        """Выполнить операцию в одной транзакции и закрыть её безусловно."""
        async with self.sessions.begin() as session:
            return await operation(session, *args, **kwargs)

    async def fails(self, error, operation, *args, **kwargs):
        """Ожидать отказ операции: откат обязателен, иначе очистка зависнет."""
        with self.assertRaises(error):
            await self.call(operation, *args, **kwargs)

    async def _create(self, session, game_id, user_id, data):
        return await lobby_service.create_join_request(session, game_id, user_id, data)

    async def request(self, game_id, user_id=None, message="Возьмите меня"):
        return await self.call(self._create, game_id, user_id or self.player_id,
                               JoinRequestCreate(message=message))

    async def request_fails(self, error, game_id):
        await self.fails(error, self._create, game_id, self.player_id,
                         JoinRequestCreate(message="Возьмите меня"))

    async def row(self, game_id, user_id):
        """Состояние заявки в схеме: статус и автор решения."""
        async with self.sessions() as session:
            result = await session.execute(
                select(
                    REQUESTS.c.status,
                    REQUESTS.c.decided_by,
                    REQUESTS.c.decided_at.is_not(None),
                )
                .where(REQUESTS.c.game_id == game_id, REQUESTS.c.user_id == user_id)
                .order_by(REQUESTS.c.created_at, REQUESTS.c.id)
            )
            return [tuple(row) for row in result.all()]

    async def membership(self, game_id, user_id):
        """Строка участия: роль и активность, либо None."""
        async with self.sessions() as session:
            result = await session.execute(
                select(PARTY.c.role_in_game, PARTY.c.is_active)
                .where(PARTY.c.game_id == game_id, PARTY.c.user_id == user_id)
            )
            row = result.one_or_none()
            return None if row is None else tuple(row)

    async def add_member(self, game_id, user_id, *, role="player", active=True):
        async with self.sessions.begin() as session:
            await session.execute(
                text(
                    "INSERT INTO party (id, game_id, user_id, role_in_game, is_active) "
                    "VALUES (:id, :game, :user, :role, :active)"
                ),
                {"id": uuid4(), "game": game_id, "user": user_id, "role": role, "active": active},
            )

    async def create_system(self) -> UUID:
        """Карточка системы, на которой можно опубликовать выпуск."""
        system_id = uuid4()

        async with self.sessions.begin() as session:
            await session.execute(
                text(
                    "INSERT INTO game_systems (id, name, slug, rules_engine_version, is_active) "
                    "VALUES (:id, :name, :slug, '1.0', true)"
                ),
                system_values(system_id),
            )

        return system_id

    async def publish_version(self, system_id, *, version_number=1) -> UUID:
        """Опубликованный выпуск механики системы."""
        version_id = uuid4()

        async with self.sessions.begin() as session:
            await session.execute(VERSIONS.insert().values(
                id=version_id,
                system_id=system_id,
                version_number=version_number,
                source_draft_revision=1,
                mechanic_json=profile_to_mechanic(
                    RulesProfile.model_validate(_PROFILE).model_dump(mode="json")
                ),
                rules_engine_version="1.0",
            ))

        return version_id

    # ─── заявка и решение ───────────────────────────

    async def test_request_stays_pending_and_adds_no_membership(self):
        """Заявка игрока не даёт вступление сама по себе."""
        game_id = await self.create_game()

        created = await self.request(game_id)

        self.assertEqual(created.status, "pending")
        self.assertEqual(created.message, "Возьмите меня")
        self.assertIsNone(created.decided_at)
        self.assertEqual(await self.row(game_id, self.player_id), [("pending", None, False)])
        self.assertIsNone(await self.membership(game_id, self.player_id))

    async def test_master_confirmation_grants_membership(self):
        """Подтверждение мастера даёт вступление ролью игрока."""
        game_id = await self.create_game()
        created = await self.request(game_id)

        decided = await self.call(
            lobby_service.decide_join_request, game_id, created.id, self.master_id, accept=True
        )

        self.assertEqual(decided.status, "accepted")
        self.assertEqual(decided.decided_by, self.master_id)
        self.assertIsNotNone(decided.decided_at)
        self.assertEqual(await self.membership(game_id, self.player_id), ("player", True))

    async def test_master_rejection_keeps_player_out(self):
        """Отклонённая заявка не создаёт участия."""
        game_id = await self.create_game()
        created = await self.request(game_id)

        decided = await self.call(
            lobby_service.decide_join_request, game_id, created.id, self.master_id, accept=False
        )

        self.assertEqual(decided.status, "rejected")
        self.assertIsNone(await self.membership(game_id, self.player_id))

    async def test_decision_twice_is_rejected(self):
        """Повторное решение по закрытой заявке отклоняется."""
        game_id = await self.create_game()
        created = await self.request(game_id)
        await self.call(
            lobby_service.decide_join_request, game_id, created.id, self.master_id, accept=True
        )

        await self.fails(
            errors.GameStateConflict,
            lobby_service.decide_join_request, game_id, created.id, self.master_id, accept=False,
        )

        self.assertEqual(await self.row(game_id, self.player_id), [("accepted", self.master_id, True)])

    async def test_duplicate_pending_request_is_rejected(self):
        """Повтор нажатия не плодит второй открытой заявки."""
        game_id = await self.create_game()
        await self.request(game_id)

        await self.request_fails(errors.GameStateConflict, game_id)

        self.assertEqual(len(await self.row(game_id, self.player_id)), 1)

    async def test_request_after_rejection_is_allowed(self):
        """После отказа игрок вправе попытаться снова."""
        game_id = await self.create_game()
        created = await self.request(game_id)
        await self.call(
            lobby_service.decide_join_request, game_id, created.id, self.master_id, accept=False
        )

        again = await self.request(game_id, message="Я исправился")

        self.assertEqual(again.status, "pending")
        self.assertEqual(
            await self.row(game_id, self.player_id),
            [("rejected", self.master_id, True), ("pending", None, False)],
        )

    async def test_player_cancels_own_pending_request(self):
        """Игрок отзывает заявку до решения мастера."""
        game_id = await self.create_game()
        await self.request(game_id)

        cancelled = await self.call(lobby_service.cancel_join_request, game_id, self.player_id)

        self.assertEqual(cancelled.status, "cancelled")
        self.assertEqual(cancelled.decided_by, self.player_id)

        # Повторный отзыв нечего отзываться.
        await self.fails(errors.JoinRequestNotFound, lobby_service.cancel_join_request, game_id,
                         self.player_id)

    async def test_cancelled_request_cannot_be_decided(self):
        """Отозванную заявку мастер уже не подтверждает."""
        game_id = await self.create_game()
        created = await self.request(game_id)
        await self.call(lobby_service.cancel_join_request, game_id, self.player_id)

        await self.fails(
            errors.GameStateConflict,
            lobby_service.decide_join_request, game_id, created.id, self.master_id, accept=True,
        )

        self.assertIsNone(await self.membership(game_id, self.player_id))

    # ─── границы схемы ──────────────────────────────

    async def test_scheme_blocks_parallel_duplicate(self):
        """Частичный уникальный индекс держит дубликат даже мимо сервиса."""
        game_id = await self.create_game()
        await self.request(game_id)

        with self.assertRaises(IntegrityError):
            async with self.sessions.begin() as session:
                await session.execute(
                    text(
                        "INSERT INTO game_join_requests (id, game_id, user_id, status) "
                        "VALUES (:id, :game, :user, 'pending')"
                    ),
                    {"id": uuid4(), "game": game_id, "user": self.player_id},
                )

    async def test_pending_request_must_have_no_decision(self):
        """Схема не допускает решения у неоткрытой заявки."""
        game_id = await self.create_game()

        with self.assertRaises(IntegrityError):
            async with self.sessions.begin() as session:
                await session.execute(
                    text(
                        "INSERT INTO game_join_requests "
                        "(id, game_id, user_id, status, decided_at) "
                        "VALUES (:id, :game, :user, 'pending', now())"
                    ),
                    {"id": uuid4(), "game": game_id, "user": self.player_id},
                )

    # ─── права вступления ───────────────────────────

    async def test_invite_only_and_private_games_refuse_requests(self):
        """Игры «по приглашению» и закрытые заявку не принимают."""
        for privacy in ("invite_only", "private"):
            game_id = await self.create_game(privacy=privacy)

            with self.subTest(privacy=privacy):
                await self.request_fails(errors.GameAccessDenied, game_id)

    async def test_friends_only_game_accepts_request(self):
        """Игра для друзей заявку принимает: решение остаётся за мастером."""
        game_id = await self.create_game(privacy="friends_only")

        created = await self.request(game_id)

        self.assertEqual(created.status, "pending")

    async def test_archived_game_refuses_requests(self):
        """Архивированная игра заявок не принимает."""
        game_id = await self.create_game(status="archived")

        await self.request_fails(errors.GameStateConflict, game_id)

    async def test_banned_player_cannot_request(self):
        """Забаненный игрок не может подать заявку."""
        game_id = await self.create_game()
        await self.add_member(game_id, self.player_id, role="banned", active=False)

        await self.request_fails(errors.GameAccessDenied, game_id)

    async def test_banned_player_cannot_be_admitted_by_request(self):
        """Забаненного после подачи заявки игрока мастер не допускает."""
        game_id = await self.create_game()
        created = await self.request(game_id)

        # Бан оформляется записью участия, как это делает мастер.
        await self.add_member(game_id, self.player_id, role="banned", active=False)

        await self.fails(
            errors.GameAccessDenied,
            lobby_service.decide_join_request, game_id, created.id, self.master_id, accept=True,
        )

        self.assertEqual(await self.row(game_id, self.player_id), [("pending", None, False)])

    async def test_active_member_cannot_request(self):
        """Действующему участнику заявка не нужна."""
        game_id = await self.create_game()
        await self.add_member(game_id, self.player_id)

        await self.request_fails(errors.GameStateConflict, game_id)

    # ─── доступ к списку и решению ──────────────────

    async def test_only_master_sees_and_decides(self):
        """Список заявок и решение принадлежат мастеру."""
        game_id = await self.create_game()
        created = await self.request(game_id)

        await self.fails(errors.GameAccessDenied, lobby_service.list_join_requests, game_id,
                         self.stranger_id)
        await self.fails(
            errors.GameAccessDenied,
            lobby_service.decide_join_request, game_id, created.id, self.stranger_id, accept=True,
        )

        visible = await self.call(lobby_service.list_join_requests, game_id, self.master_id)

        self.assertEqual([item.id for item in visible], [created.id])

    async def test_list_filters_by_status(self):
        """По умолчанию видны только неоткрытые заявки."""
        game_id = await self.create_game()
        created = await self.request(game_id)
        await self.call(
            lobby_service.decide_join_request, game_id, created.id, self.master_id, accept=True
        )

        pending = await self.call(lobby_service.list_join_requests, game_id, self.master_id)
        accepted = await self.call(
            lobby_service.list_join_requests, game_id, self.master_id, status="accepted"
        )

        self.assertEqual(pending, [])
        self.assertEqual([item.id for item in accepted], [created.id])

    async def test_foreign_request_is_not_visible(self):
        """Заявка другой игры недоступна для решения."""
        game_id = await self.create_game()
        other_game_id = await self.create_game()
        created = await self.request(game_id)

        await self.fails(
            errors.JoinRequestNotFound,
            lobby_service.decide_join_request, other_game_id, created.id, self.master_id, accept=True,
        )

    # ─── создание игры на выпуске (вторая половина ПР-09) ─────────

    async def test_game_is_created_on_published_version(self):
        """Игра создаётся на опубликованном выпуске своей системы."""
        system_id = await self.create_system()
        version_id = await self.publish_version(system_id)

        game = await self.call(
            lobby_service.create_game, self.master_id,
            GameCreate(system_id=system_id, rules_version_id=version_id, title="На выпуске"),
        )

        self.assertEqual(game.rules_version_id, version_id)
        self.assertEqual(game.system_id, system_id)
        # Мастер входит в состав игры сразу, иначе он не увидит свою игру.
        self.assertEqual(await self.membership(game.id, self.master_id), ("assistant_dm", True))

    async def test_game_on_foreign_version_is_rejected(self):
        """Выпуск чужой системы отклоняется с диагностикой, а не IntegrityError."""
        system_id = await self.create_system()
        other_version_id = await self.publish_version(await self.create_system())

        with self.assertRaises(errors.GameStateConflict) as caught:
            await self.call(
                lobby_service.create_game, self.master_id,
                GameCreate(system_id=system_id, rules_version_id=other_version_id, title="Чужой выпуск"),
            )

        self.assertIn("не принадлежит", str(caught.exception))

    async def test_game_without_version_is_still_created(self):
        """Игра без выпуска остаётся возможной: привязка необязательна."""
        system_id = await self.create_system()

        game = await self.call(
            lobby_service.create_game, self.master_id,
            GameCreate(system_id=system_id, title="Без выпуска"),
        )

        self.assertIsNone(game.rules_version_id)


if __name__ == "__main__":
    unittest.main()
