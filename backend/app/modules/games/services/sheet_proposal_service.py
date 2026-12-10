# backend/app/modules/games/services/sheet_proposal_service.py

"""Межсессионные предложения изменений листа персонажа (ТЗ §6.1, ПР-12).

Правила раздела:
* игрок подаёт изменения отдельным набором с предпросмотром;
* мастер принимает или отклоняет набор целиком или частично;
* неподтверждённые предложения отменяются при начале следующей сессии;
* предложения не смешиваются с переносимыми игровыми запросами (заявки на
  вступление и передача мастерства живут в своих таблицах).

Транзакция принадлежит вызывающему коду: сервис только читает и пишет,
commit/rollback делает HTTP-граница модуля (`write_operation`).
"""

from __future__ import annotations

from datetime import datetime, timezone
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm.exc import StaleDataError
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import lazyload, selectinload

from backend.app.modules.characters.models import CharacterSheet
from backend.app.modules.game_systems.models.system_versions import GameSystemMechanicVersion
from backend.app.modules.game_systems.rules.mechanic_codec import mechanic_to_profile
from backend.app.modules.game_systems.rules.rules_engine import apply_sheet_changes, evaluate_sheet_state
from backend.app.modules.game_systems.schemas.game_rules import RulesProfile, SheetState
from backend.app.modules.games import errors
from backend.app.modules.games.models.lobby import GameObjectControl, Session as GameSession
from backend.app.modules.games.models.proposals import GameSheetProposal, GameSheetProposalItem
from backend.app.modules.games.schemas.proposals import ProposalCreate
from backend.app.modules.games.services import lobby_service


async def _get_sheet(session: AsyncSession, game_id: UUID, sheet_id: UUID, *, lock: bool = False) -> CharacterSheet:
	"""Лист игры; чужая игра и чужой лист дают 404, а не раскрытие."""
	statement = (
		select(CharacterSheet)
		.where(CharacterSheet.id == sheet_id, CharacterSheet.game_id == game_id)
		.options(lazyload("*"))
		.execution_options(populate_existing=True)
	)

	if lock:
		statement = statement.with_for_update()

	sheet = (await session.execute(statement)).scalar_one_or_none()

	if sheet is None:
		raise errors.CharacterSheetNotFound("Лист персонажа этой игры не найден")

	return sheet


async def _is_active_controller(session: AsyncSession, sheet_id: UUID, user_id: UUID) -> bool:
	"""Временное управление даёт право подать правки так же, как владельцу."""
	now = datetime.now(timezone.utc)
	statement = select(GameObjectControl.id).where(
		GameObjectControl.sheet_id == sheet_id,
		GameObjectControl.controller_id == user_id,
		GameObjectControl.status == "active",
		GameObjectControl.expires_at > now,
	)
	return (await session.execute(statement)).scalar_one_or_none() is not None


async def _has_active_session(session: AsyncSession, game_id: UUID) -> bool:
	statement = select(GameSession.id).where(
		GameSession.game_id == game_id,
		GameSession.is_active.is_(True),
	).limit(1)
	return (await session.execute(statement)).scalar_one_or_none() is not None


async def _load_profile_state(
	session: AsyncSession,
	sheet: CharacterSheet,
) -> tuple[RulesProfile, SheetState]:
	"""Закреплённый профиль листа и сохранённое числовое состояние."""
	if sheet.state_json is None or sheet.state_rules_version_id is None:
		raise errors.GameStateConflict(
			"Состояние листа ещё не инициализировано: предложение не из чего строить"
		)

	version = (
		await session.execute(
			select(GameSystemMechanicVersion)
			.where(GameSystemMechanicVersion.id == sheet.state_rules_version_id)
			.options(lazyload("*"))
			.execution_options(populate_existing=True)
		)
	).scalar_one_or_none()

	if version is None:
		raise errors.GameStateConflict("Закреплённая публикация правил листа не найдена")

	try:
		profile = RulesProfile.model_validate(mechanic_to_profile(version.mechanic_json))
		state = SheetState.model_validate(sheet.state_json)
		evaluate_sheet_state(profile, state)
	except ValueError as exc:
		raise errors.GameStateConflict(
			"Сохранённое состояние листа не поддерживается числовым исполнителем"
		) from exc

	return profile, state


def _preview(
	state: SheetState,
	before: dict[str, int],
	after: dict[str, int],
	changes: dict[str, int],
	revision: int,
) -> dict:
	"""Предпросмотр набора: что было, что станет и производные до/после."""
	return {
		"base_revision": revision,
		"attributes": [
			{
				"code": code,
				"current": state.attributes[code],
				"proposed": value,
			}
			for code, value in sorted(changes.items())
		],
		"derived_before": dict(before),
		"derived_after": dict(after),
	}


def _proposal_statement():
	return (
		select(GameSheetProposal)
		.options(selectinload(GameSheetProposal.items))
		.execution_options(populate_existing=True)
	)


async def _get_proposal(
	session: AsyncSession,
	game_id: UUID,
	proposal_id: UUID,
	*,
	lock: bool = False,
) -> GameSheetProposal:
	statement = _proposal_statement().where(
		GameSheetProposal.id == proposal_id,
		GameSheetProposal.game_id == game_id,
	)

	if lock:
		statement = statement.with_for_update()

	proposal = (await session.execute(statement)).scalar_one_or_none()

	if proposal is None:
		raise errors.ProposalNotFound("Предложение изменений не найдено")

	return proposal


async def create_proposal(
	session: AsyncSession,
	game_id: UUID,
	sheet_id: UUID,
	author_id: UUID,
	data: ProposalCreate,
) -> GameSheetProposal:
	"""Подать набор изменений: только между сессиями и только по своему листу."""
	lobby_service._require_clean_session(session)
	game = await lobby_service._get_game(session, game_id)

	if await _has_active_session(session, game_id):
		raise errors.GameStateConflict(
			"В игре идёт сессия: изменения подаются между сессиями"
		)

	sheet = await _get_sheet(session, game_id, sheet_id, lock=True)

	if sheet.player_id != author_id and not await _is_active_controller(session, sheet_id, author_id):
		raise errors.GameAccessDenied("Подать изменения может владелец листа или его управляющий")

	if data.expected_revision is not None and sheet.revision != data.expected_revision:
		raise errors.GameStateConflict("Лист уже изменён. Обновите предпросмотр")

	pending = (
		await session.execute(
			select(GameSheetProposal.id).where(
				GameSheetProposal.game_id == game_id,
				GameSheetProposal.sheet_id == sheet_id,
				GameSheetProposal.author_id == author_id,
				GameSheetProposal.status == "pending",
			)
		)
	).scalar_one_or_none()

	if pending is not None:
		raise errors.GameStateConflict("У этого листа уже есть неподтверждённый набор изменений")

	profile, state = await _load_profile_state(session, sheet)
	changes = dict(data.changes.attributes)
	before = evaluate_sheet_state(profile, state).derived

	try:
		updated = apply_sheet_changes(profile, state, data.changes)
	except ValueError as exc:
		raise errors.InvalidGameInput(f"Изменение не соответствует правилам: {exc}") from exc

	after = evaluate_sheet_state(profile, updated).derived

	proposal = GameSheetProposal(
		game_id=game_id,
		sheet_id=sheet_id,
		author_id=author_id,
		message=data.message,
		base_revision=sheet.revision,
		preview_json=_preview(state, before, after, changes, sheet.revision),
	)
	proposal.items = [
		GameSheetProposalItem(attribute_code=code, proposed_value=value)
		for code, value in sorted(changes.items())
	]
	session.add(proposal)

	try:
		await session.flush()
	except IntegrityError as exc:
		raise errors.GameStateConflict("У этого листа уже есть неподтверждённый набор изменений") from exc

	return proposal


async def list_proposals(session: AsyncSession, game_id: UUID, user_id: UUID) -> list[GameSheetProposal]:
	"""Мастер видит все наборы игры, участник — только свои."""
	game = await lobby_service._get_game(session, game_id)
	statement = _proposal_statement().where(GameSheetProposal.game_id == game_id)

	if game.master_id != user_id:
		await lobby_service.get_game(session, game_id, user_id)
		statement = statement.where(GameSheetProposal.author_id == user_id)

	statement = statement.order_by(GameSheetProposal.created_at.desc(), GameSheetProposal.id)
	return list((await session.execute(statement)).scalars().all())


async def get_proposal(
	session: AsyncSession,
	game_id: UUID,
	proposal_id: UUID,
	user_id: UUID,
) -> GameSheetProposal:
	game = await lobby_service._get_game(session, game_id)
	proposal = await _get_proposal(session, game_id, proposal_id)

	if proposal.author_id != user_id and game.master_id != user_id:
		raise errors.GameAccessDenied("Предложение изменений недоступно")

	return proposal


async def cancel_proposal(
	session: AsyncSession,
	game_id: UUID,
	proposal_id: UUID,
	author_id: UUID,
) -> None:
	"""Отозвать набор может только его автор и только до решения мастера."""
	lobby_service._require_clean_session(session)
	await lobby_service._get_game(session, game_id)
	proposal = await _get_proposal(session, game_id, proposal_id, lock=True)

	if proposal.author_id != author_id:
		raise errors.GameAccessDenied("Отозвать набор может только его автор")

	if proposal.status != "pending":
		raise errors.GameStateConflict("Набор уже закрыт и не может быть отозван")

	proposal.status = "cancelled"
	proposal.decided_at = datetime.now(timezone.utc)
	await session.flush()


async def decide_proposal(
	session: AsyncSession,
	game_id: UUID,
	proposal_id: UUID,
	master_id: UUID,
	accepted_attributes: list[str],
) -> GameSheetProposal:
	"""Решение мастера: набор целиком, частично или отклонение."""
	lobby_service._require_clean_session(session)
	game = await lobby_service._require_master(session, game_id, master_id)
	proposal = await _get_proposal(session, game_id, proposal_id, lock=True)

	if proposal.status != "pending":
		raise errors.GameStateConflict("Набор уже закрыт")

	known = {item.attribute_code for item in proposal.items}
	accepted = set(accepted_attributes)
	unknown = sorted(accepted - known)

	if unknown:
		raise errors.InvalidGameInput("В наборе нет показателей: " + ", ".join(unknown))

	now = datetime.now(timezone.utc)
	applied = {
		item.attribute_code: item.proposed_value
		for item in proposal.items
		if item.attribute_code in accepted
	}

	if applied:
		sheet = await _get_sheet(session, game_id, proposal.sheet_id, lock=True)

		if sheet.revision != proposal.base_revision:
			raise errors.GameStateConflict(
				"Лист изменён после подачи набора: предпросмотр устарел"
			)

		profile, state = await _load_profile_state(session, sheet)

		try:
			updated = apply_sheet_changes(profile, state, {"attributes": applied})
		except ValueError as exc:
			raise errors.GameStateConflict(
				f"Принятые изменения не соответствуют текущим правилам: {exc}"
			) from exc

		sheet.state_json = updated.model_dump(mode="json")

		try:
			await session.flush()
		except StaleDataError as exc:
			raise errors.GameStateConflict("Лист изменён другой операцией") from exc

	for item in proposal.items:
		item.status = "accepted" if item.attribute_code in accepted else "rejected"
		item.decided_at = now

	if not accepted:
		proposal.status = "rejected"
	elif len(accepted) == len(proposal.items):
		proposal.status = "accepted"
	else:
		proposal.status = "partially_accepted"

	proposal.decided_by = master_id
	proposal.decided_at = now
	await session.flush()

	return proposal


async def cancel_pending_for_game(session: AsyncSession, game_id: UUID) -> int:
	"""Отменить неподтверждённые наборы при начале следующей сессии.

	Переносимые игровые запросы (заявки на вступление, передача мастерства)
	здесь не затрагиваются: у них свои таблицы и свой жизненный цикл.
	"""
	now = datetime.now(timezone.utc)
	proposals = (
		await session.execute(
			select(GameSheetProposal).where(
				GameSheetProposal.game_id == game_id,
				GameSheetProposal.status == "pending",
			)
		)
	).scalars().all()

	for proposal in proposals:
		proposal.status = "cancelled"
		proposal.decided_at = now

	return len(proposals)
