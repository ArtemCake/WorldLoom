# tests/python/games/test_sheet_proposals.py

"""ПР-12: межсессионные предложения изменений листа (ТЗ §6.1).

ТЗ: «Между сессиями мастер готовит кампанию, не переписывая историю.
Игрок подаёт изменения на согласование отдельным набором с предпросмотром.
Мастер принимает или отклоняет набор целиком или частично; неподтверждённые
предложения отменяются при начале следующей сессии и не смешиваются с
переносимыми игровыми запросами».

Сценарии:

* набор подаёт владелец листа (или его временный управляющий), не посторонний;
* предпросмотр считает сервер: текущее и предполагаемое значение, производные;
* пока идёт сессия, набор не подать; повторный набор до решения запрещён;
* неизвестный показатель и нарушение диапазона отклоняются до записи;
* мастер принимает набор целиком, частично или отклоняет;
* принятые значения применяются к листу, отклонённые — нет;
* устаревшая ревизия листа не даёт применить набор молча;
* автор отзывает набор до решения, после решения — нельзя;
* начало следующей сессии отменяет неподтверждённые наборы;
* заявки на вступление начало сессии не отменяет (запросы переносимые).
"""

from __future__ import annotations

import os
import unittest
from uuid import UUID, uuid4

from sqlalchemy import select, text
from sqlalchemy.engine import make_url
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.pool import NullPool

from backend.app.infrastructure.database.model_registry import configure_models

configure_models()

from backend.app.modules.characters.models import CharacterSheet
from backend.app.modules.game_systems.models.system_versions import GameSystemMechanicVersion
from backend.app.modules.game_systems.rules.mechanic_codec import profile_to_mechanic
from backend.app.modules.game_systems.schemas.game_rules import RulesProfile
from backend.app.modules.games import errors
from backend.app.modules.games.models.lobby import GameJoinRequest
from backend.app.modules.games.models.proposals import GameSheetProposal
from backend.app.modules.games.schemas.lobby import JoinRequestCreate, SessionCreate
from backend.app.modules.games.schemas.proposals import ProposalCreate
from backend.app.modules.games.services import lobby_service, sheet_proposal_service
from tests.python.rules.pg_support import (
	USER_INSERT_SQL,
	PostgresTestCase,
	apply_migrations,
	require_connection,
	system_values,
	user_values,
)

SHEETS = CharacterSheet.__table__
VERSIONS = GameSystemMechanicVersion.__table__
PROPOSALS = GameSheetProposal.__table__
JOIN_REQUESTS = GameJoinRequest.__table__

#: Два показателя и производный от силы: предпросмотр должен видеть расчёт.
_PROFILE = {
	"schema_version": 4,
	"calculations": {
		"attributes": {
			"constitution": {"label": "Телосложение", "min_value": 0, "max_value": 20},
			"strength": {"label": "Сила", "min_value": 0, "max_value": 20},
		},
		"derived": {
			"athletics": {
				"label": "Атлетика",
				"formula": {
					"operation": "multiply",
					"arguments": ["attribute.strength", 2],
				},
			},
		},
	},
	"initial_attributes": {"constitution": 10, "strength": 10},
	"resources": {},
}

#: Сохранённое состояние листа: сила 8 → производная атлетика 16.
_STATE = {"schema_version": 1, "attributes": {"constitution": 10, "strength": 8}}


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


class SheetProposalTests(PostgresTestCase):
	"""Межсессионные предложения: подача, предпросмотр, решение, отмена."""

	async def asyncSetUp(self):
		url = database_url()
		await require_connection(url)

		self.schema = f"wl_p12sp_{uuid4().hex}"
		self.master_id = uuid4()
		self.player_id = uuid4()
		self.other_id = uuid4()
		self.stranger_id = uuid4()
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

			for identifier in (self.master_id, self.player_id, self.other_id, self.stranger_id):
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

	async def create_game(self, *, privacy: str = "public") -> tuple[UUID, UUID]:
		"""Игра с системой и опубликованной механикой; вернуть игру и версию."""
		game_id = uuid4()
		version_id = uuid4()

		async with self.sessions.begin() as session:
			system_id = uuid4()
			await session.execute(
				text(
					"INSERT INTO game_systems (id, name, slug, rules_engine_version, is_active) "
					"VALUES (:id, :name, :slug, '1.0', true)"
				),
				system_values(system_id),
			)
			await session.execute(
				VERSIONS.insert().values(
					id=version_id,
					system_id=system_id,
					version_number=1,
					source_draft_revision=1,
					mechanic_json=profile_to_mechanic(self.profile.model_dump(mode="json")),
					rules_engine_version="1.0",
				)
			)
			await session.execute(
				text(
					"INSERT INTO games (id, master_id, system_id, rules_version_id, "
					"title, status, campaign_format, privacy_level, "
					"is_homebrew_allowed, next_map_number) "
					"VALUES (:id, :master, :sys, :version, :title, 'active', 'campaign', :priv, false, 1)"
				),
				{
					"id": game_id,
					"master": self.master_id,
					"sys": system_id,
					"version": version_id,
					"title": f"Игра {uuid4().hex[:8]}",
					"priv": privacy,
				},
			)

		return game_id, version_id

	async def add_member(self, game_id, user_id):
		async with self.sessions.begin() as session:
			await session.execute(
				text(
					"INSERT INTO party (id, game_id, user_id, role_in_game, is_active) "
					"VALUES (:id, :game, :user, 'player', true)"
				),
				{"id": uuid4(), "game": game_id, "user": user_id},
			)

	async def create_sheet(self, game_id, version_id, user_id=None, *, state=None, initialized=True):
		sheet_id = uuid4()
		raw_state = (state if state is not None else _STATE) if initialized else None

		async with self.sessions.begin() as session:
			await session.execute(
				SHEETS.insert().values(
					id=sheet_id,
					player_id=user_id or self.player_id,
					game_id=game_id,
					state_json=raw_state,
					state_rules_version_id=version_id if initialized else None,
					revision=1,
					is_active_in_game=True,
				)
			)

		return sheet_id

	async def call(self, operation, *args, **kwargs):
		async with self.sessions.begin() as session:
			return await operation(session, *args, **kwargs)

	async def fails(self, error, operation, *args, **kwargs):
		with self.assertRaises(error):
			await self.call(operation, *args, **kwargs)

	async def prepare(self, *, state=None) -> tuple[UUID, UUID]:
		"""Игра + участник + лист с инициализированным состоянием."""
		game_id, version_id = await self.create_game()
		await self.add_member(game_id, self.player_id)
		sheet_id = await self.create_sheet(game_id, version_id, state=state)
		return game_id, sheet_id

	async def propose(self, game_id, sheet_id, changes, *, author_id=None, expected_revision=None):
		return await self.call(
			sheet_proposal_service.create_proposal,
			game_id,
			sheet_id,
			author_id or self.player_id,
			ProposalCreate(changes={"attributes": changes}, expected_revision=expected_revision),
		)

	async def decide(self, game_id, proposal_id, accepted, *, master_id=None):
		return await self.call(
			sheet_proposal_service.decide_proposal,
			game_id,
			proposal_id,
			master_id or self.master_id,
			accepted,
		)

	async def sheet_row(self, sheet_id):
		async with self.sessions() as session:
			row = (
				await session.execute(
					select(SHEETS.c.revision, SHEETS.c.state_json).where(SHEETS.c.id == sheet_id)
				)
			).one()
			return row.revision, row.state_json

	async def proposal_row(self, proposal_id):
		async with self.sessions() as session:
			return (
				await session.execute(
					select(
						PROPOSALS.c.status,
						PROPOSALS.c.decided_by,
						PROPOSALS.c.decided_at,
						PROPOSALS.c.base_revision,
					).where(PROPOSALS.c.id == proposal_id)
				)
			).one()

	# ─── подача и предпросмотр ─────────────────────────────────────────────

	async def test_owner_submits_proposal_with_server_preview(self):
		game_id, sheet_id = await self.prepare()

		proposal = await self.propose(game_id, sheet_id, {"strength": 12})

		self.assertEqual(proposal.status, "pending")
		self.assertEqual(proposal.base_revision, 1)
		self.assertEqual([item.attribute_code for item in proposal.items], ["strength"])
		self.assertEqual(proposal.items[0].proposed_value, 12)
		self.assertEqual(proposal.items[0].status, "pending")

		preview = proposal.preview_json
		self.assertEqual(preview["attributes"], [{"code": "strength", "current": 8, "proposed": 12}])
		self.assertEqual(preview["derived_before"], {"athletics": 16})
		self.assertEqual(preview["derived_after"], {"athletics": 24})

	async def test_sheet_is_untouched_by_submission(self):
		game_id, sheet_id = await self.prepare()

		await self.propose(game_id, sheet_id, {"strength": 12})

		revision, state = await self.sheet_row(sheet_id)
		self.assertEqual(revision, 1)
		self.assertEqual(state["attributes"]["strength"], 8)

	async def test_stranger_cannot_submit_proposal(self):
		game_id, sheet_id = await self.prepare()

		await self.fails(
			errors.GameAccessDenied,
			sheet_proposal_service.create_proposal,
			game_id,
			sheet_id,
			self.stranger_id,
			ProposalCreate(changes={"attributes": {"strength": 12}}),
		)

	async def test_other_player_cannot_submit_for_foreign_sheet(self):
		game_id, sheet_id = await self.prepare()
		await self.add_member(game_id, self.other_id)

		await self.fails(
			errors.GameAccessDenied,
			sheet_proposal_service.create_proposal,
			game_id,
			sheet_id,
			self.other_id,
			ProposalCreate(changes={"attributes": {"strength": 12}}),
		)

	async def test_sheet_of_another_game_is_not_found(self):
		game_id, _ = await self.prepare()
		foreign_game_id, foreign_version_id = await self.create_game()
		await self.add_member(foreign_game_id, self.player_id)
		foreign_sheet_id = await self.create_sheet(foreign_game_id, foreign_version_id)

		await self.fails(
			errors.CharacterSheetNotFound,
			sheet_proposal_service.create_proposal,
			game_id,
			foreign_sheet_id,
			self.player_id,
			ProposalCreate(changes={"attributes": {"strength": 12}}),
		)

	async def test_unknown_attribute_is_rejected_before_write(self):
		game_id, sheet_id = await self.prepare()

		await self.fails(
			errors.InvalidGameInput,
			sheet_proposal_service.create_proposal,
			game_id,
			sheet_id,
			self.player_id,
			ProposalCreate(changes={"attributes": {"charisma": 5}}),
		)

		async with self.sessions() as session:
			count = len((await session.execute(select(PROPOSALS.c.id))).all())
		self.assertEqual(count, 0)

	async def test_out_of_range_value_is_rejected(self):
		game_id, sheet_id = await self.prepare()

		await self.fails(
			errors.InvalidGameInput,
			sheet_proposal_service.create_proposal,
			game_id,
			sheet_id,
			self.player_id,
			ProposalCreate(changes={"attributes": {"strength": 99}}),
		)

	async def test_second_pending_proposal_for_same_sheet_is_rejected(self):
		game_id, sheet_id = await self.prepare()
		await self.propose(game_id, sheet_id, {"strength": 12})

		await self.fails(
			errors.GameStateConflict,
			sheet_proposal_service.create_proposal,
			game_id,
			sheet_id,
			self.player_id,
			ProposalCreate(changes={"attributes": {"constitution": 12}}),
		)

	async def test_stale_expected_revision_is_rejected(self):
		game_id, sheet_id = await self.prepare()

		await self.fails(
			errors.GameStateConflict,
			sheet_proposal_service.create_proposal,
			game_id,
			sheet_id,
			self.player_id,
			ProposalCreate(changes={"attributes": {"strength": 12}}, expected_revision=7),
		)

	async def test_uninitialized_sheet_state_is_rejected(self):
		game_id, version_id = await self.create_game()
		await self.add_member(game_id, self.player_id)
		sheet_id = await self.create_sheet(game_id, version_id, state=None, initialized=False)

		await self.fails(
			errors.GameStateConflict,
			sheet_proposal_service.create_proposal,
			game_id,
			sheet_id,
			self.player_id,
			ProposalCreate(changes={"attributes": {"strength": 12}}),
		)

	async def test_proposal_is_not_submitted_during_active_session(self):
		game_id, sheet_id = await self.prepare()
		await self.call(lobby_service.start_session, game_id, self.master_id, SessionCreate(title="Сессия"))

		await self.fails(
			errors.GameStateConflict,
			sheet_proposal_service.create_proposal,
			game_id,
			sheet_id,
			self.player_id,
			ProposalCreate(changes={"attributes": {"strength": 12}}),
		)

	# ─── решение мастера ───────────────────────────────────────────────────

	async def test_master_accepts_whole_set(self):
		game_id, sheet_id = await self.prepare()
		proposal = await self.propose(game_id, sheet_id, {"strength": 12, "constitution": 14})

		decided = await self.decide(game_id, proposal.id, ["strength", "constitution"])

		self.assertEqual(decided.status, "accepted")
		self.assertEqual({item.status for item in decided.items}, {"accepted"})
		self.assertEqual(decided.decided_by, self.master_id)
		self.assertIsNotNone(decided.decided_at)

		revision, state = await self.sheet_row(sheet_id)
		self.assertEqual(revision, 2)
		self.assertEqual(state["attributes"], {"constitution": 14, "strength": 12})

	async def test_master_accepts_part_of_set(self):
		game_id, sheet_id = await self.prepare()
		proposal = await self.propose(game_id, sheet_id, {"strength": 12, "constitution": 14})

		decided = await self.decide(game_id, proposal.id, ["strength"])

		self.assertEqual(decided.status, "partially_accepted")
		statuses = {item.attribute_code: item.status for item in decided.items}
		self.assertEqual(statuses, {"strength": "accepted", "constitution": "rejected"})

		_, state = await self.sheet_row(sheet_id)
		self.assertEqual(state["attributes"]["strength"], 12)
		self.assertEqual(state["attributes"]["constitution"], 10)

	async def test_master_rejects_whole_set(self):
		game_id, sheet_id = await self.prepare()
		proposal = await self.propose(game_id, sheet_id, {"strength": 12})

		decided = await self.decide(game_id, proposal.id, [])

		self.assertEqual(decided.status, "rejected")
		self.assertEqual([item.status for item in decided.items], ["rejected"])

		revision, state = await self.sheet_row(sheet_id)
		self.assertEqual(revision, 1)
		self.assertEqual(state["attributes"]["strength"], 8)

	async def test_non_master_cannot_decide(self):
		game_id, sheet_id = await self.prepare()
		proposal = await self.propose(game_id, sheet_id, {"strength": 12})

		await self.fails(
			errors.GameAccessDenied,
			sheet_proposal_service.decide_proposal,
			game_id,
			proposal.id,
			self.player_id,
			["strength"],
		)

	async def test_unknown_attribute_in_decision_is_rejected(self):
		game_id, sheet_id = await self.prepare()
		proposal = await self.propose(game_id, sheet_id, {"strength": 12})

		await self.fails(
			errors.InvalidGameInput,
			sheet_proposal_service.decide_proposal,
			game_id,
			proposal.id,
			self.master_id,
			["charisma"],
		)

	async def test_second_decision_on_closed_set_is_rejected(self):
		game_id, sheet_id = await self.prepare()
		proposal = await self.propose(game_id, sheet_id, {"strength": 12})
		await self.decide(game_id, proposal.id, ["strength"])

		await self.fails(
			errors.GameStateConflict,
			sheet_proposal_service.decide_proposal,
			game_id,
			proposal.id,
			self.master_id,
			["strength"],
		)

	async def test_stale_sheet_blocks_decision(self):
		"""Лист изменился после подачи — набор не применяется молча."""
		game_id, sheet_id = await self.prepare()
		proposal = await self.propose(game_id, sheet_id, {"strength": 12})

		async with self.sessions.begin() as session:
			await session.execute(
				SHEETS.update()
				.where(SHEETS.c.id == sheet_id)
				.values(
					state_json={"schema_version": 1, "attributes": {"constitution": 10, "strength": 9}},
					revision=SHEETS.c.revision + 1,
				)
			)

		await self.fails(
			errors.GameStateConflict,
			sheet_proposal_service.decide_proposal,
			game_id,
			proposal.id,
			self.master_id,
			["strength"],
		)

		_, state = await self.sheet_row(sheet_id)
		self.assertEqual(state["attributes"]["strength"], 9)

	# ─── отзыв и списки ────────────────────────────────────────────────────

	async def test_author_cancels_proposal_and_can_submit_again(self):
		game_id, sheet_id = await self.prepare()
		proposal = await self.propose(game_id, sheet_id, {"strength": 12})

		await self.call(sheet_proposal_service.cancel_proposal, game_id, proposal.id, self.player_id)

		status, decided_by, decided_at, _ = await self.proposal_row(proposal.id)
		self.assertEqual(status, "cancelled")
		self.assertIsNone(decided_by)
		self.assertIsNotNone(decided_at)

		again = await self.propose(game_id, sheet_id, {"constitution": 12})
		self.assertEqual(again.status, "pending")

	async def test_non_author_cannot_cancel(self):
		game_id, sheet_id = await self.prepare()
		proposal = await self.propose(game_id, sheet_id, {"strength": 12})

		await self.fails(
			errors.GameAccessDenied,
			sheet_proposal_service.cancel_proposal,
			game_id,
			proposal.id,
			self.other_id,
		)

	async def test_decided_proposal_cannot_be_cancelled(self):
		game_id, sheet_id = await self.prepare()
		proposal = await self.propose(game_id, sheet_id, {"strength": 12})
		await self.decide(game_id, proposal.id, [])

		await self.fails(
			errors.GameStateConflict,
			sheet_proposal_service.cancel_proposal,
			game_id,
			proposal.id,
			self.player_id,
		)

	async def test_player_sees_own_sets_and_master_sees_all(self):
		game_id, sheet_id = await self.prepare()
		await self.add_member(game_id, self.other_id)
		other_sheet_id = await self.create_sheet(game_id, await self._version_of(game_id), self.other_id)

		own = await self.propose(game_id, sheet_id, {"strength": 12})
		foreign = await self.propose(
			game_id, other_sheet_id, {"constitution": 12}, author_id=self.other_id
		)

		mine = await self.call(sheet_proposal_service.list_proposals, game_id, self.player_id)
		self.assertEqual({proposal.id for proposal in mine}, {own.id})

		all_of_game = await self.call(sheet_proposal_service.list_proposals, game_id, self.master_id)
		self.assertEqual({proposal.id for proposal in all_of_game}, {own.id, foreign.id})

	async def test_stranger_cannot_list_proposals(self):
		game_id, _ = await self.prepare()

		await self.fails(
			errors.GameAccessDenied,
			sheet_proposal_service.list_proposals,
			game_id,
			self.stranger_id,
		)

	async def test_foreign_author_cannot_read_proposal(self):
		game_id, sheet_id = await self.prepare()
		await self.add_member(game_id, self.other_id)
		proposal = await self.propose(game_id, sheet_id, {"strength": 12})

		await self.fails(
			errors.GameAccessDenied,
			sheet_proposal_service.get_proposal,
			game_id,
			proposal.id,
			self.other_id,
		)

	# ─── начало следующей сессии ───────────────────────────────────────────

	async def test_session_start_cancels_pending_proposals(self):
		game_id, sheet_id = await self.prepare()
		proposal = await self.propose(game_id, sheet_id, {"strength": 12})

		await self.call(lobby_service.start_session, game_id, self.master_id, SessionCreate(title="Следующая"))

		status, decided_by, decided_at, _ = await self.proposal_row(proposal.id)
		self.assertEqual(status, "cancelled")
		self.assertIsNone(decided_by)
		self.assertIsNotNone(decided_at)

	async def test_session_start_keeps_transferable_join_requests(self):
		"""Отмена предложений не задевает переносимые игровые запросы."""
		game_id, sheet_id = await self.prepare()
		await self.propose(game_id, sheet_id, {"strength": 12})

		join_game_id, _ = await self.create_game()
		await self.call(
			lobby_service.create_join_request,
			join_game_id,
			self.other_id,
			JoinRequestCreate(message="Возьмите в игру"),
		)

		await self.call(lobby_service.start_session, game_id, self.master_id, SessionCreate())

		async with self.sessions() as session:
			statuses = (
				await session.execute(
					select(JOIN_REQUESTS.c.status).where(JOIN_REQUESTS.c.game_id == join_game_id)
				)
			).scalars().all()
		self.assertEqual(statuses, ["pending"])

	# ─── вспомогательное ───────────────────────────────────────────────────

	async def _version_of(self, game_id):
		async with self.sessions() as session:
			return (
				await session.execute(
					text("SELECT rules_version_id FROM games WHERE id = :id"),
					{"id": game_id},
				)
			).scalar_one()
