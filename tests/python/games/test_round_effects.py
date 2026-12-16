# tests/python/games/test_round_effects.py

"""События времени боя: раунд и границы хода (ТЗ §6.4, ПР-17).

Проверяет: длительность раунда хранится у очереди конкретного боя и
корректируется мастером вручную; на границе раунда сервер двигает счётчик
раундов эффектов участников и снимает истёкшее; начало и конец конкретного
хода двигают счётчик ходов и снимают эффекты по end_events; тик не
затрагивает чужие листы; публичное состояние боя не раскрывает игровой лист
участника.
"""

from __future__ import annotations
import os
import unittest
from uuid import uuid4

from sqlalchemy import insert, text
from sqlalchemy.engine import make_url
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.pool import NullPool

from backend.app.infrastructure.database.model_registry import configure_models
from backend.app.modules.characters.models import CharacterSheet
from backend.app.modules.characters.schemas.effect_schemas import (
	EffectInstanceApplyIn,
	EffectModifierIn,
)
from backend.app.modules.characters.services import effect_service
from backend.app.modules.game_systems.models.game_systems import GameSystem
from backend.app.modules.games.errors import GameAccessDenied, InvalidGameInput
from backend.app.modules.games.models.lobby import (
	Game,
	InitiativeTracker,
	Party,
	Session as GameSession,
)
from backend.app.modules.games.services.initiative_service import (
	get_combat_state,
	next_turn,
	set_round_duration,
	start_combat,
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
_SHEETS = CharacterSheet.__table__


class RoundEffectsTests(PostgresTestCase):
	"""Раунд и эффекты на PostgreSQL."""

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

		self.schema = f"wl_round_{uuid4().hex}"
		self.master_id = uuid4()
		self.player_id = uuid4()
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

	async def new_sheet(self, owner_id=None):
		"""Игровой лист участника: на него в очереди ссылается ключ combat."""
		sheet_id = uuid4()
		async with self.sessions.begin() as session:
			await session.execute(
				_SHEETS.insert().values(
					id=sheet_id,
					player_id=owner_id or self.player_id,
					game_id=self.game_id,
					state_json=None,
					revision=1,
					is_active_in_game=True,
				)
			)

		return sheet_id

	async def apply_effect(self, sheet_id, duration_value=None, duration_unit=None, end_events=None):
		"""Наложить эффект на лист: длительность и события прекращения."""
		async with self.sessions.begin() as session:
			sheet = await session.get(CharacterSheet, sheet_id)
			return await effect_service.apply_effect(
				session,
				sheet,
				EffectInstanceApplyIn(
					source_type="spell",
					modifiers=[EffectModifierIn(code="strength", value=2)],
					duration_value=duration_value,
					duration_unit=duration_unit,
					end_events=end_events,
				),
			)

	async def instances(self, sheet_id):
		async with self.sessions() as session:
			sheet = await session.get(CharacterSheet, sheet_id)
			read = await effect_service.read_effect_instances(session, sheet)

		return read.items

	async def order(self, sheet_id):
		return [{"name": "Герой", "initiative": 15, "character_sheet_id": str(sheet_id)}]

	# ------------------------------------------------------------------ #
	#  Длительность раунда
	# ------------------------------------------------------------------ #

	async def test_start_combat_stores_round_duration(self):
		async with self.sessions() as session:
			tracker = await start_combat(
				session, self.session_id, self.master_id,
				[{"name": "Герой", "initiative": 15}], round_duration_seconds=6,
			)
			await session.commit()

		self.assertEqual(tracker.round_duration_seconds, 6)

	async def test_start_combat_without_duration_leaves_it_unset(self):
		async with self.sessions() as session:
			tracker = await start_combat(
				session, self.session_id, self.master_id, [{"name": "Герой"}],
			)
			await session.commit()

		self.assertIsNone(tracker.round_duration_seconds)

	async def test_master_adjusts_round_duration(self):
		async with self.sessions() as session:
			await start_combat(
				session, self.session_id, self.master_id, [{"name": "Герой"}],
			)
			tracker = await set_round_duration(session, self.session_id, self.master_id, 12)
			await session.commit()

		self.assertEqual(tracker.round_duration_seconds, 12)

	async def test_round_duration_rejects_out_of_range(self):
		async with self.sessions() as session:
			await start_combat(
				session, self.session_id, self.master_id, [{"name": "Герой"}],
			)
			with self.assertRaises(InvalidGameInput):
				await set_round_duration(session, self.session_id, self.master_id, 0)

	async def test_round_duration_requires_master(self):
		async with self.sessions() as session:
			await start_combat(
				session, self.session_id, self.master_id, [{"name": "Герой"}],
			)
			with self.assertRaises(GameAccessDenied):
				await set_round_duration(session, self.session_id, self.player_id, 12)

	async def test_combat_state_reports_round_duration(self):
		async with self.sessions() as session:
			await start_combat(
				session, self.session_id, self.master_id, [{"name": "Герой"}],
				round_duration_seconds=6,
			)
			state = await get_combat_state(session, self.session_id, self.master_id)

		self.assertEqual(state["round_duration_seconds"], 6)

	# ------------------------------------------------------------------ #
	#  Событие раунда
	# ------------------------------------------------------------------ #

	async def test_round_end_ticks_participant_effects(self):
		sheet_id = await self.new_sheet()
		await self.apply_effect(sheet_id)

		async with self.sessions() as session:
			await start_combat(session, self.session_id, self.master_id, await self.order(sheet_id))
			await session.commit()

		async with self.sessions() as session:
			await next_turn(session, self.session_id, self.master_id)
			await session.commit()

		items = await self.instances(sheet_id)
		self.assertEqual(items[0].rounds_elapsed, 1)
		self.assertEqual(items[0].status, "active")

	async def test_round_end_withdraws_exhausted_duration(self):
		sheet_id = await self.new_sheet()
		await self.apply_effect(sheet_id, duration_value=1, duration_unit="rounds")

		async with self.sessions() as session:
			await start_combat(session, self.session_id, self.master_id, await self.order(sheet_id))
			await session.commit()

		async with self.sessions() as session:
			await next_turn(session, self.session_id, self.master_id)
			await session.commit()

		items = await self.instances(sheet_id)
		self.assertEqual(items[0].status, "withdrawn")

	async def test_round_duration_advances_game_time(self):
		"""Длительность раунда — течение игрового времени на границе раунда."""
		sheet_id = await self.new_sheet()
		await self.apply_effect(sheet_id, duration_value=1, duration_unit="minutes")

		async with self.sessions() as session:
			await start_combat(
				session, self.session_id, self.master_id, await self.order(sheet_id),
				round_duration_seconds=60,
			)
			await session.commit()

		async with self.sessions() as session:
			await next_turn(session, self.session_id, self.master_id)
			await session.commit()

		items = await self.instances(sheet_id)
		self.assertEqual(items[0].status, "withdrawn")
		self.assertEqual(items[0].game_seconds_elapsed, 60)

	async def test_round_without_duration_leaves_game_time_alone(self):
		sheet_id = await self.new_sheet()
		await self.apply_effect(sheet_id, duration_value=1, duration_unit="minutes")

		async with self.sessions() as session:
			await start_combat(session, self.session_id, self.master_id, await self.order(sheet_id))
			await session.commit()

		async with self.sessions() as session:
			await next_turn(session, self.session_id, self.master_id)
			await session.commit()

		items = await self.instances(sheet_id)
		self.assertEqual(items[0].status, "active")
		self.assertEqual(items[0].game_seconds_elapsed, 0)

	async def test_mid_round_turn_does_not_tick_effects(self):
		sheet_id = await self.new_sheet()
		await self.apply_effect(sheet_id)

		async with self.sessions() as session:
			await start_combat(
				session, self.session_id, self.master_id,
				[
					{"name": "Герой", "initiative": 15, "character_sheet_id": str(sheet_id)},
					{"name": "Орк", "initiative": 12},
				],
			)
			await session.commit()

		async with self.sessions() as session:
			await next_turn(session, self.session_id, self.master_id)
			await session.commit()

		items = await self.instances(sheet_id)
		self.assertEqual(items[0].rounds_elapsed, 0)

	async def test_tick_skips_other_sheets(self):
		own_sheet = await self.new_sheet()
		other_sheet = await self.new_sheet()
		await self.apply_effect(own_sheet)
		await self.apply_effect(other_sheet)

		async with self.sessions() as session:
			await start_combat(session, self.session_id, self.master_id, await self.order(own_sheet))
			await session.commit()

		async with self.sessions() as session:
			await next_turn(session, self.session_id, self.master_id)
			await session.commit()

		self.assertEqual((await self.instances(own_sheet))[0].rounds_elapsed, 1)
		self.assertEqual((await self.instances(other_sheet))[0].rounds_elapsed, 0)

	async def test_missing_sheet_in_order_does_not_break_turn(self):
		missing = uuid4()

		async with self.sessions() as session:
			await start_combat(session, self.session_id, self.master_id, await self.order(missing))
			await session.commit()

		async with self.sessions() as session:
			tracker = await next_turn(session, self.session_id, self.master_id)
			await session.commit()

		self.assertEqual(tracker.round_number, 2)

	# ------------------------------------------------------------------ #
	#  Границы хода
	# ------------------------------------------------------------------ #

	async def test_combat_start_ticks_first_turn(self):
		sheet_id = await self.new_sheet()
		await self.apply_effect(sheet_id)

		async with self.sessions() as session:
			await start_combat(session, self.session_id, self.master_id, await self.order(sheet_id))
			await session.commit()

		items = await self.instances(sheet_id)
		self.assertEqual(items[0].turns_elapsed, 1)
		self.assertEqual(items[0].rounds_elapsed, 0)

	async def test_turn_start_event_withdraws_on_combat_start(self):
		sheet_id = await self.new_sheet()
		await self.apply_effect(sheet_id, end_events=["turn_start"])

		async with self.sessions() as session:
			await start_combat(session, self.session_id, self.master_id, await self.order(sheet_id))
			await session.commit()

		items = await self.instances(sheet_id)
		self.assertEqual(items[0].status, "withdrawn")

	async def test_turn_end_event_withdraws_on_turn_change(self):
		sheet_id = await self.new_sheet()
		await self.apply_effect(sheet_id, end_events=["turn_end"])

		async with self.sessions() as session:
			await start_combat(session, self.session_id, self.master_id, await self.order(sheet_id))
			await session.commit()

		async with self.sessions() as session:
			await next_turn(session, self.session_id, self.master_id)
			await session.commit()

		items = await self.instances(sheet_id)
		self.assertEqual(items[0].status, "withdrawn")

	async def test_turn_duration_expires_after_two_turns(self):
		sheet_id = await self.new_sheet()
		await self.apply_effect(sheet_id, duration_value=2, duration_unit="turns")

		async with self.sessions() as session:
			await start_combat(session, self.session_id, self.master_id, await self.order(sheet_id))
			await session.commit()

		self.assertEqual((await self.instances(sheet_id))[0].status, "active")

		async with self.sessions() as session:
			await next_turn(session, self.session_id, self.master_id)
			await session.commit()

		items = await self.instances(sheet_id)
		self.assertEqual(items[0].turns_elapsed, 2)
		self.assertEqual(items[0].status, "withdrawn")

	async def test_turn_tick_does_not_expire_round_duration(self):
		sheet_id = await self.new_sheet()
		await self.apply_effect(sheet_id, duration_value=1, duration_unit="rounds")

		async with self.sessions() as session:
			await start_combat(session, self.session_id, self.master_id, await self.order(sheet_id))
			await session.commit()

		items = await self.instances(sheet_id)
		self.assertEqual(items[0].turns_elapsed, 1)
		self.assertEqual(items[0].status, "active")

	async def test_turn_event_affects_only_current_actor(self):
		first_sheet = await self.new_sheet()
		second_sheet = await self.new_sheet()
		await self.apply_effect(first_sheet)
		await self.apply_effect(second_sheet, end_events=["turn_end"])

		async with self.sessions() as session:
			await start_combat(
				session, self.session_id, self.master_id,
				[
					{"name": "Герой", "initiative": 15, "character_sheet_id": str(first_sheet)},
					{"name": "Орк", "initiative": 12, "character_sheet_id": str(second_sheet)},
				],
			)
			await session.commit()

		async with self.sessions() as session:
			await next_turn(session, self.session_id, self.master_id)
			await session.commit()

		self.assertEqual((await self.instances(first_sheet))[0].turns_elapsed, 2)
		self.assertEqual((await self.instances(second_sheet))[0].status, "active")

	async def test_simultaneous_order_has_no_turn_bounds(self):
		sheet_id = await self.new_sheet()
		await self.apply_effect(sheet_id, end_events=["turn_start"])

		async with self.sessions() as session:
			await start_combat(
				session, self.session_id, self.master_id, await self.order(sheet_id),
				order_mode="simultaneous",
			)
			await session.commit()

		items = await self.instances(sheet_id)
		self.assertEqual(items[0].turns_elapsed, 0)
		self.assertEqual(items[0].status, "active")

	async def test_grouped_order_ticks_whole_group(self):
		first_sheet = await self.new_sheet()
		second_sheet = await self.new_sheet()
		await self.apply_effect(first_sheet)
		await self.apply_effect(second_sheet)

		async with self.sessions() as session:
			await start_combat(
				session, self.session_id, self.master_id,
				[
					{"name": "Герой", "group": "союзники", "character_sheet_id": str(first_sheet)},
					{"name": "Жрица", "group": "союзники", "character_sheet_id": str(second_sheet)},
					{"name": "Орк", "group": "враги"},
				],
				order_mode="grouped",
			)
			await session.commit()

		self.assertEqual((await self.instances(first_sheet))[0].turns_elapsed, 1)
		self.assertEqual((await self.instances(second_sheet))[0].turns_elapsed, 1)

		async with self.sessions() as session:
			tracker = await next_turn(session, self.session_id, self.master_id)
			await session.commit()

		self.assertEqual(tracker.current_index, 2)
		self.assertEqual((await self.instances(first_sheet))[0].turns_elapsed, 2)
		self.assertEqual((await self.instances(second_sheet))[0].turns_elapsed, 2)

	# ------------------------------------------------------------------ #
	#  Ключ участника
	# ------------------------------------------------------------------ #

	async def test_combat_state_does_not_expose_sheet_id(self):
		sheet_id = await self.new_sheet()

		async with self.sessions() as session:
			await start_combat(session, self.session_id, self.master_id, await self.order(sheet_id))
			state = await get_combat_state(session, self.session_id, self.master_id)

		self.assertEqual(state["turn_order"], [{"name": "Герой", "initiative": 15}])

	async def test_order_rejects_non_uuid_sheet_id(self):
		async with self.sessions() as session:
			with self.assertRaises(InvalidGameInput):
				await start_combat(
					session, self.session_id, self.master_id,
					[{"name": "Герой", "character_sheet_id": "не-uuid"}],
				)

	async def test_order_without_sheet_id_is_accepted(self):
		async with self.sessions() as session:
			tracker = await start_combat(
				session, self.session_id, self.master_id, [{"name": "Гоблин", "initiative": 8}],
			)
			await session.commit()

		self.assertEqual(tracker.turn_order_json[0]["name"], "Гоблин")

	async def test_round_duration_survives_reload(self):
		async with self.sessions() as session:
			await start_combat(
				session, self.session_id, self.master_id, [{"name": "Герой"}],
				round_duration_seconds=6,
			)
			await session.commit()

		async with self.sessions() as session:
			stored = await session.get(InitiativeTracker, self.session_id)
			self.assertEqual(stored.round_duration_seconds, 6)


if __name__ == "__main__":
	unittest.main()