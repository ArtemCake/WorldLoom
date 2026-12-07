# tests/python/games/test_master_transfers.py

"""ПР-10: передача мастерства только после согласия нового мастера (ТЗ §6.1).

ТЗ требует: «У игры ровно один действующий мастер. Передача роли — после
согласия нового мастера». Здесь проверяется вторая половина: предложение
мастера, согласие получателя, истечение срока, отзыв и границы прав.

Сценарии:

* предложить мастерство может только действующий мастер;
* себе, не-участнику, неактивному и забаненному получателю — отказ;
* на архивированной игре и со сроком в прошлом — отказ;
* одновременно только одно неоткрытое предложение на игру;
* отказ получателя мастерство не меняет, согласие — переключает;
* решение принимает только получатель;
* истёкшее предложение закрывается как expired и не закрепляет мастерство;
* мастер может отозвать предложение до решения;
* входящие видны получателю, а мастеру — общий список игры;
* после передачи старый мастер теряет права мастера.
"""

from __future__ import annotations

import os
import unittest
from datetime import datetime, timedelta, timezone
from uuid import UUID, uuid4

from sqlalchemy import select, text
from sqlalchemy.engine import make_url
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.pool import NullPool

from backend.app.infrastructure.database.model_registry import configure_models

configure_models()

from backend.app.modules.games import errors
from backend.app.modules.games.models.lobby import MasterTransfer
from backend.app.modules.games.schemas.lobby import MasterTransferOffer
from backend.app.modules.games.services import lobby_service
from tests.python.rules.pg_support import (
    USER_INSERT_SQL,
    PostgresTestCase,
    apply_migrations,
    require_connection,
    system_values,
    user_values,
)

TRANSFERS = MasterTransfer.__table__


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


class MasterTransferTests(PostgresTestCase):
    """Передача мастерства: предложение, согласие, срок и права."""

    async def asyncSetUp(self):
        url = database_url()
        await require_connection(url)

        self.schema = f"wl_p10mt_{uuid4().hex}"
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

    # ─── инфраструктура ────────────────────────────────────────────────────

    async def create_game(self, *, privacy: str = "invite_only", status: str = "active") -> UUID:
        """Создать игру с собственной системой; мастер — self.master_id."""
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

    async def add_member(self, game_id, user_id, *, role="player", active=True):
        async with self.sessions.begin() as session:
            await session.execute(
                text(
                    "INSERT INTO party (id, game_id, user_id, role_in_game, is_active) "
                    "VALUES (:id, :game, :user, :role, :active)"
                ),
                {"id": uuid4(), "game": game_id, "user": user_id, "role": role, "active": active},
            )

    async def master_of(self, game_id):
        async with self.sessions() as session:
            return (
                await session.execute(text("SELECT master_id FROM games WHERE id = :id"), {"id": game_id})
            ).scalar_one()

    async def transfer_row(self, game_id, transfer_id=None):
        """Строка предложения в схеме: статус и отметка решения."""
        statement = select(
            TRANSFERS.c.id,
            TRANSFERS.c.status,
            TRANSFERS.c.expires_at,
            TRANSFERS.c.decided_at,
        ).where(TRANSFERS.c.game_id == game_id)
        if transfer_id is not None:
            statement = statement.where(TRANSFERS.c.id == transfer_id)

        async with self.sessions() as session:
            return [tuple(row) for row in (await session.execute(statement.order_by(TRANSFERS.c.created_at))).all()]

    async def expire_now(self, transfer_id):
        """Просрочить предложение в обход сервиса: время идёт только вперёд."""
        async with self.sessions.begin() as session:
            await session.execute(
                text("UPDATE game_master_transfers SET expires_at = now() - interval '1 minute' WHERE id = :id"),
                {"id": transfer_id},
            )

    async def offer(self, game_id, to_user_id=None, *, expires_at=None, actor_id=None):
        return await self.call(
            lobby_service.offer_master_transfer,
            game_id,
            actor_id or self.master_id,
            MasterTransferOffer(to_user_id=to_user_id or self.player_id, expires_at=expires_at),
        )

    async def offer_fails(self, error, game_id, to_user_id=None, *, expires_at=None, actor_id=None):
        await self.fails(
            error,
            lobby_service.offer_master_transfer,
            game_id,
            actor_id or self.master_id,
            MasterTransferOffer(to_user_id=to_user_id or self.player_id, expires_at=expires_at),
        )

    async def decide(self, game_id, transfer_id, *, accept=True, user_id=None):
        return await self.call(
            lobby_service.decide_master_transfer,
            game_id,
            transfer_id,
            user_id or self.player_id,
            accept=accept,
        )

    async def decide_fails(self, error, game_id, transfer_id, *, accept=True, user_id=None):
        await self.fails(
            error,
            lobby_service.decide_master_transfer,
            game_id,
            transfer_id,
            user_id or self.player_id,
            accept=accept,
        )

    async def prepared_game(self) -> UUID:
        """Игра с одним активным игроком-получателем."""
        game_id = await self.create_game()
        await self.add_member(game_id, self.player_id)
        return game_id

    # ─── предложение ───────────────────────────────────────────────────────

    async def test_only_master_may_offer(self):
        """Предложение не от мастера отклоняется."""
        game_id = await self.prepared_game()

        await self.offer_fails(errors.GameAccessDenied, game_id, actor_id=self.player_id)

    async def test_offer_to_self_rejected(self):
        """Мастер не может предложить мастерство себе."""
        game_id = await self.prepared_game()

        await self.offer_fails(errors.InvalidGameInput, game_id, to_user_id=self.master_id)

    async def test_archived_game_rejects_offer(self):
        """На архивированной игре мастерство не передаётся."""
        game_id = await self.create_game(status="archived")
        await self.add_member(game_id, self.player_id)

        await self.offer_fails(errors.GameStateConflict, game_id)

    async def test_offer_requires_active_member(self):
        """Получатель должен быть активным участником игры."""
        game_id = await self.prepared_game()

        await self.offer_fails(errors.PartyMemberNotFound, game_id, to_user_id=self.stranger_id)

    async def test_inactive_member_cannot_receive(self):
        """Неактивный участник мастерство не получает."""
        game_id = await self.create_game()
        await self.add_member(game_id, self.player_id, active=False)

        await self.offer_fails(errors.PartyMemberNotFound, game_id)

    async def test_banned_member_cannot_receive(self):
        """Забаненному участнику мастерство не предлагается."""
        game_id = await self.create_game()
        await self.add_member(game_id, self.player_id, role="banned", active=True)

        await self.offer_fails(errors.GameAccessDenied, game_id)

    async def test_deadline_must_be_in_future(self):
        """Срок согласия в прошлом — отказ до записи."""
        game_id = await self.prepared_game()
        past = datetime.now(timezone.utc) - timedelta(minutes=5)

        await self.offer_fails(errors.InvalidGameInput, game_id, expires_at=past)
        self.assertEqual(await self.transfer_row(game_id), [])

    async def test_default_deadline_is_a_day(self):
        """Без срока предложение живёт сутки."""
        game_id = await self.prepared_game()
        before = datetime.now(timezone.utc)

        transfer = await self.offer(game_id)

        self.assertEqual(transfer.status, "pending")
        self.assertAlmostEqual(
            transfer.expires_at,
            before + timedelta(hours=24),
            delta=timedelta(seconds=5),
        )

    async def test_single_pending_offer_per_game(self):
        """Второе неоткрытое предложение отклоняется; после отзыва — можно снова."""
        game_id = await self.prepared_game()
        first = await self.offer(game_id)

        await self.offer_fails(errors.GameStateConflict, game_id)

        await self.call(lobby_service.cancel_master_transfer, game_id, first.id, self.master_id)
        second = await self.offer(game_id)

        self.assertNotEqual(first.id, second.id)
        self.assertEqual(second.status, "pending")

    # ─── отзыв мастером ────────────────────────────────────────────────────

    async def test_master_cancels_pending_offer(self):
        """Мастер отзывает предложение до согласия."""
        game_id = await self.prepared_game()
        transfer = await self.offer(game_id)

        cancelled = await self.call(
            lobby_service.cancel_master_transfer, game_id, transfer.id, self.master_id,
        )

        self.assertEqual(cancelled.status, "cancelled")
        self.assertIsNotNone(cancelled.decided_at)

    async def test_player_cannot_cancel(self):
        """Получатель не может отменить предложение вместо мастера."""
        game_id = await self.prepared_game()
        transfer = await self.offer(game_id)

        await self.fails(
            errors.GameAccessDenied,
            lobby_service.cancel_master_transfer,
            game_id,
            transfer.id,
            self.player_id,
        )

    async def test_cancel_closed_offer_rejected(self):
        """Закрытое предложение повторно не отменяется."""
        game_id = await self.prepared_game()
        transfer = await self.offer(game_id)
        await self.decide(game_id, transfer.id, accept=False)

        await self.fails(
            errors.GameStateConflict,
            lobby_service.cancel_master_transfer,
            game_id,
            transfer.id,
            self.master_id,
        )

    # ─── решение получателя ────────────────────────────────────────────────

    async def test_only_receiver_decides(self):
        """Решение принимает только адресат: ни мастер, ни посторонний."""
        game_id = await self.prepared_game()
        transfer = await self.offer(game_id)

        await self.decide_fails(errors.GameAccessDenied, game_id, transfer.id, user_id=self.master_id)
        await self.decide_fails(errors.GameAccessDenied, game_id, transfer.id, user_id=self.stranger_id)

        self.assertEqual(await self.master_of(game_id), self.master_id)

    async def test_reject_keeps_master(self):
        """Отказ закрывает предложение и мастерство не передаёт."""
        game_id = await self.prepared_game()
        transfer = await self.offer(game_id)

        rejected = await self.decide(game_id, transfer.id, accept=False)

        self.assertEqual(rejected.status, "rejected")
        self.assertIsNotNone(rejected.decided_at)
        self.assertEqual(await self.master_of(game_id), self.master_id)

    async def test_accept_switches_master(self):
        """Согласие переключает единственного мастера игры."""
        game_id = await self.prepared_game()
        transfer = await self.offer(game_id)

        accepted = await self.decide(game_id, transfer.id, accept=True)

        self.assertEqual(accepted.status, "accepted")
        self.assertIsNotNone(accepted.decided_at)
        self.assertEqual(await self.master_of(game_id), self.player_id)

    async def test_old_master_loses_rights(self):
        """После передачи старый мастер больше не мастер, а новый — мастер."""
        game_id = await self.prepared_game()
        transfer = await self.offer(game_id)
        await self.decide(game_id, transfer.id, accept=True)

        self.assertFalse(await self.call(lobby_service.is_game_master, game_id, self.master_id))
        self.assertTrue(await self.call(lobby_service.is_game_master, game_id, self.player_id))

        # Старый мастер уже не может распоряжаться мастерством.
        await self.offer_fails(errors.GameAccessDenied, game_id, actor_id=self.master_id)

    async def test_closed_offer_cannot_be_decided_again(self):
        """Повторное решение по закрытому предложению отклоняется."""
        game_id = await self.prepared_game()
        transfer = await self.offer(game_id)
        await self.decide(game_id, transfer.id, accept=False)

        await self.decide_fails(errors.GameStateConflict, game_id, transfer.id, accept=True)

    async def test_transfer_of_other_game_not_found(self):
        """Предложение чужой игры по этому маршруту не находится."""
        first = await self.prepared_game()
        second = await self.prepared_game()
        transfer = await self.offer(first)

        await self.decide_fails(errors.MasterTransferNotFound, second, transfer.id)

    # ─── срок ──────────────────────────────────────────────────────────────

    async def test_expired_offer_cannot_be_decided(self):
        """Просроченное предложение не даёт переключить мастерство."""
        game_id = await self.prepared_game()
        transfer = await self.offer(game_id)
        await self.expire_now(transfer.id)

        await self.decide_fails(errors.GameStateConflict, game_id, transfer.id, accept=True)
        # Мастерство не переключено: откат транзакции + срок истёк.
        self.assertEqual(await self.master_of(game_id), self.master_id)

    async def test_expired_offer_hidden_from_incoming(self):
        """Просроченное предложение не показывается получателю во входящих."""
        game_id = await self.prepared_game()
        transfer = await self.offer(game_id)
        await self.expire_now(transfer.id)

        incoming = await self.call(lobby_service.list_incoming_master_transfers, self.player_id)

        self.assertEqual(incoming, [])

    # ─── выдачи ────────────────────────────────────────────────────────────

    async def test_incoming_visible_to_receiver_only(self):
        """Входящие видит получатель, а не мастер и не посторонний."""
        game_id = await self.prepared_game()
        transfer = await self.offer(game_id)

        incoming = await self.call(lobby_service.list_incoming_master_transfers, self.player_id)
        self.assertEqual([item.id for item in incoming], [transfer.id])

        self.assertEqual(await self.call(lobby_service.list_incoming_master_transfers, self.master_id), [])
        self.assertEqual(await self.call(lobby_service.list_incoming_master_transfers, self.stranger_id), [])

    async def test_game_list_belongs_to_master(self):
        """Общий список предложений игры доступен только мастеру."""
        game_id = await self.prepared_game()
        transfer = await self.offer(game_id)

        listed = await self.call(lobby_service.list_master_transfers, game_id, self.master_id)
        self.assertEqual([item.id for item in listed], [transfer.id])

        await self.fails(
            errors.GameAccessDenied,
            lobby_service.list_master_transfers,
            game_id,
            self.player_id,
        )


if __name__ == "__main__":
    unittest.main()
