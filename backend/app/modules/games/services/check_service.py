# backend/app/modules/games/services/check_service.py

"""Бросок проверки за игровым столом через общее вычислительное ядро.

Игра — это контекст с побочными эффектами: здесь проверяются права,
читается закреплённая публикация правил и состояние листа, а итог
сохраняется. Само вычисление выполняет ``game_systems.rules.check_engine`` —
тот же модуль, который обслуживает ручную пробу и предпросмотр (ТЗ §10).

Модификатор не принимается от клиента: он получается расчётом профиля по
состоянию листа. Клиент называет только выражение броска и ссылки
показателей, поэтому проба автора и бросок игрока не могут разойтись.
"""

from __future__ import annotations
from uuid import UUID
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import lazyload
from backend.app.modules.characters.models import CharacterSheet
from backend.app.modules.game_systems.models.system_versions import GameSystemMechanicVersion
from backend.app.modules.game_systems.rules.check_engine import (CheckOutcome, CheckRequest, CheckResolutionError, resolve_check)
from backend.app.modules.game_systems.rules.mechanic_codec import mechanic_to_profile
from backend.app.modules.game_systems.schemas.game_rules import RulesProfile, SheetState
from backend.app.modules.games import errors
from backend.app.modules.games.models.lobby import DiceRoll, Party
from backend.app.modules.games.schemas.dice import GameCheckIn
from backend.app.modules.games.services import game_state_access as access
from backend.app.modules.games.services.dice_service import validate_party


async def _load_sheet(session: AsyncSession, party_id: UUID, game_id: UUID) -> CharacterSheet:
	"""Лист участника, по которому считается модификатор."""
	sheet = (
		await session.execute(
			select(CharacterSheet)
			.where(
				CharacterSheet.party_id == party_id,
				CharacterSheet.game_id == game_id,
			)
			.options(lazyload("*"))
			.execution_options(populate_existing=True)
		)
	).scalar_one_or_none()

	if sheet is None:
		raise errors.InvalidGameInput("У участника нет листа персонажа в этой игре")

	return sheet


async def _load_profile(session: AsyncSession, version_id: UUID) -> RulesProfile:
	"""Профиль из опубликованного снимка механики, закрепленного за игрой."""
	version = (
		await session.execute(
			select(GameSystemMechanicVersion)
			.where(GameSystemMechanicVersion.id == version_id)
			.options(lazyload("*"))
			.execution_options(populate_existing=True)
		)
	).scalar_one_or_none()

	if version is None:
		raise errors.GameStateConflict("Закреплённая публикация правил не найдена")

	try:
		return RulesProfile.model_validate(mechanic_to_profile(version.mechanic_json))
	except ValueError as error:
		raise errors.GameStateConflict("Формат закреплённой публикации правил не поддерживается исполнителем") from error


async def roll_check(session: AsyncSession, session_id: UUID, actor_id: UUID, data: GameCheckIn) -> DiceRoll:
	"""Бросить проверку и сохранить результат."""
	try:
		request = CheckRequest.build(
			dice=data.dice,
			modifiers=data.modifiers,
			advantage=data.advantage,
		)
	except CheckResolutionError as error:
		raise errors.InvalidGameInput(str(error)) from error

	context = await access.get_session_context(session, session_id, actor_id, write=True, require_active=True)

	if data.party_id is None:
		raise errors.InvalidGameInput("Для проверки нужен участник с листом персонажа")

	await validate_party(session, data.party_id, actor_id, context)

	if data.is_gm_hidden and not context.is_master:
		raise errors.GameAccessDenied("Только мастер игры может выполнять скрытые броски")

	if context.game.rules_version_id is None:
		raise errors.GameStateConflict("За игрой не закреплена публикация правил")

	sheet = await _load_sheet(session, data.party_id, context.game.id)

	if sheet.state_rules_version_id != context.game.rules_version_id:
		raise errors.GameStateConflict("Состояние листа относится к другой публикации правил")

	if sheet.state_json is None:
		raise errors.GameStateConflict("У листа персонажа ещё нет числового состояния")

	profile = await _load_profile(session, context.game.rules_version_id)

	try:
		outcome: CheckOutcome = resolve_check(
			profile,
			SheetState.model_validate(sheet.state_json),
			request,
		)
	except CheckResolutionError as error:
		raise errors.InvalidGameInput(str(error)) from error
	except ValueError as error:
		raise errors.GameStateConflict("Состояние листа не удаётся пересчитать по закреплённым правилам") from error

	dice_roll = DiceRoll(
		session_id=session_id,
		roller_id=actor_id,
		party_id=data.party_id,
		npc_id=None,
		formula=outcome.resolved_formula,
		result_total=outcome.total,
		individual_results=list(outcome.individual_results),
		advantage=None if outcome.advantage == "normal" else outcome.advantage,
		is_gm_hidden=data.is_gm_hidden,
		context_type=data.context_type or "check",
		context_target_id=data.context_target_id,
	)

	session.add(dice_roll)
	await session.flush()
	return dice_roll
