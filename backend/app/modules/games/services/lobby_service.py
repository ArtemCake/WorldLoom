# backend/app/modules/games/services/lobby_service.py

"""Прикладные операции лобби без зависимости от HTTP.

Каждая операция ожидает сессию без посторонних ожидающих изменений.
Сервис выполняет flush, но не commit и не rollback.
Вызывающий слой отвечает за фиксацию, откат и закрытие сессии.

Блокировки удерживаются до завершения внешней транзакции.
При ошибке нельзя продолжать работу с той же транзакцией без отката.
"""

from __future__ import annotations
import secrets
from datetime import datetime, timedelta, timezone
from uuid import UUID
from sqlalchemy import or_, select, update
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import lazyload
from backend.app.modules.characters.models import CharacterSheet
from backend.app.modules.game_systems.models.game_systems import GameSystem
from backend.app.modules.game_systems.models.system_versions import GameSystemMechanicVersion
from backend.app.modules.games import errors
from backend.app.modules.games.models.lobby import Game, GameJoinRequest, GameObjectControl, Invite, MasterTransfer, Party, Session as GameSession
from backend.app.modules.games.models.proposals import GameSheetProposal
from backend.app.modules.games.schemas.lobby import (
     GameCreate,
     GameUpdate,
     InviteCreate,
     JoinRequestCreate,
     MasterTransferOffer,
     ObjectControlGrant,
     SessionCreate,
     SessionUpdate,
)
from backend.app.modules.worlds import errors as world_errors
from backend.app.modules.worlds import service as world_service


DEFAULT_INVITE_LIFETIME = timedelta(minutes=10)
#: Срок жизни предложения передать мастерство. ТЗ §6.1 требует согласия, но
#: не задаёт срок; забытое предложение не должно закреплять мастерство
#: задним числом, поэтому срок ограничен и проверяется при решении.
DEFAULT_TRANSFER_LIFETIME = timedelta(hours=24)
#: Срок временного управления по умолчанию: ТЗ §6.2 требует срок, но не
#: задаёт его величину; забытая выдача не должна действовать вечно.
DEFAULT_CONTROL_LIFETIME = timedelta(hours=24)

def _require_clean_session(session: AsyncSession) -> None:
	"""Не допускать неявного сохранения посторонних ORM-изменений."""
	if session.new or session.dirty or session.deleted:
		raise RuntimeError("Операция лобби требует сессии без ожидающих ORM-изменений")

async def _get_game(session: AsyncSession, game_id: UUID, *, lock: bool = False) -> Game:
	statement = (
		select(Game)
		.where(Game.id == game_id)
		.options(lazyload("*"))
		.execution_options(populate_existing=True)
	)

	if lock:
		statement = statement.with_for_update()

	game = (await session.execute(statement)).scalar_one_or_none()

	if game is None:
		raise errors.GameNotFound("Игра не найдена")

	return game

async def _require_master(session: AsyncSession, game_id: UUID, user_id: UUID) -> Game:
	game = await _get_game(session, game_id, lock=True)

	if game.master_id != user_id:
		raise errors.GameAccessDenied("Только мастер игры может это делать")

	return game

async def _get_party(session: AsyncSession, game_id: UUID, user_id: UUID, *, lock: bool = False) -> Party | None:
	statement = (
		select(Party)
		.where(Party.game_id == game_id, Party.user_id == user_id)
		.options(lazyload("*"))
		.execution_options(populate_existing=True)
	)

	if lock:
		statement = statement.with_for_update()

	return (await session.execute(statement)).scalar_one_or_none()

async def list_games_for_user(session: AsyncSession, user_id: UUID) -> list[Game]:
	_require_clean_session(session)
	active_membership = (
		select(Party.id)
		.where(
			Party.game_id == Game.id,
			Party.user_id == user_id,
			Party.is_active.is_(True),
			Party.role_in_game != "banned",
			)
		.exists()
	)
	statement = (
		select(Game)
		.where(or_(Game.master_id == user_id, active_membership))
		.options(lazyload("*"))
		.order_by(Game.created_at.desc(), Game.id)
		.execution_options(populate_existing=True)
	)
	result = await session.execute(statement)
	return list(result.scalars().all())

async def get_game(session: AsyncSession, game_id: UUID, user_id: UUID) -> Game:
	_require_clean_session(session)
	game = await _get_game(session, game_id)

	if game.master_id == user_id:
		return game

	membership = (
		select(Party.id)
		.where(
			Party.game_id == game_id,
			Party.user_id == user_id,
			Party.is_active.is_(True),
			Party.role_in_game != "banned",
			)
		.limit(1)
	)

	if (await session.execute(membership)).scalar_one_or_none() is None:
		raise errors.GameAccessDenied("Нет доступа к этой игре")

	return game

async def list_party(session: AsyncSession, game_id: UUID, user_id: UUID) -> list[Party]:
	await get_game(session, game_id, user_id)
	statement = (
		select(Party)
		.where(Party.game_id == game_id)
		.options(lazyload("*"))
		.execution_options(populate_existing=True)
	)
	result = await session.execute(statement)
	return list(result.scalars().all())

async def _resolve_world(session: AsyncSession, world_id: UUID, system_id: UUID):
	"""Проверить, что мир доступен для новой привязки и совместим с системой.

	Мир другой системы — отказ: ТЗ §5 требует явную диагностику
	несовместимого мира вместо молчаливого закрепления.
	"""
	try:
		world = await world_service.assert_selectable(session, world_id)
		world_service.assert_compatible(world, system_id)

	except world_errors.WorldNotFound as exc:
		raise errors.GameNotFound(str(exc)) from exc

	except world_errors.WorldIncompatible as exc:
		raise errors.GameStateConflict(str(exc)) from exc

	return world

async def _resolve_rules_version(session: AsyncSession, version_id: UUID, system_id: UUID) -> None:
	"""Проверить, что выпуск механики принадлежит этой системе.

	Игра стоит на опубликованном выпуске (ТЗ §6): составной внешний ключ
	схемы не дал бы закрепить чужой выпуск, но его отказ — это
	IntegrityError без объяснения. Проверка даёт предметный отказ до вставки.
	"""
	versions = GameSystemMechanicVersion.__table__
	statement = (
		select(versions.c.id)
		.where(versions.c.id == version_id, versions.c.system_id == system_id)
		.limit(1)
	)

	if (await session.execute(statement)).scalar_one_or_none() is None:
		raise errors.GameStateConflict("Выпуск правил не принадлежит этой игровой системе")

async def create_game(session: AsyncSession, master_id: UUID, data: GameCreate) -> Game:
	_require_clean_session(session)
	systems = GameSystem.__table__
	statement = (
		select(systems.c.id, systems.c.is_active)
		.where(systems.c.id == data.system_id)
		.with_for_update()
	)
	system = (await session.execute(statement)).mappings().one_or_none()

	if system is None:
		raise errors.GameSystemNotFound("Игровая система не найдена")

	if not system["is_active"]:
		raise errors.GameStateConflict("Игровая система деактивирована. Создание новых игр недоступно.")

	if data.world_id is not None:
		await _resolve_world(session, data.world_id, data.system_id)

	# Игра обязана стоять на выпуске той же системы: схема это держит
	# составным внешним ключом, но отказ нужен предметный, а не IntegrityError.
	if data.rules_version_id is not None:
		await _resolve_rules_version(session, data.rules_version_id, data.system_id)

	game = Game(master_id=master_id, status="draft", **data.model_dump())
	session.add(game)
	await session.flush()
	session.add(Party(game_id=game.id, user_id=master_id, role_in_game="assistant_dm", is_active=True))
	await session.flush()
	return game

async def update_game(session: AsyncSession, game_id: UUID, master_id: UUID, data: GameUpdate) -> Game:
	_require_clean_session(session)
	game = await _require_master(session, game_id, master_id)
	changes = data.model_dump(exclude_unset=True)

	if "world_id" in changes:
		world_id = changes["world_id"]

		# null снимает мир: ваншот вправе остаться без мира (ТЗ §5).
		if world_id is not None:
			await _resolve_world(session, world_id, game.system_id)

	for name, value in changes.items():
		setattr(game, name, value)

	await session.flush()
	return game

async def archive_game(session: AsyncSession, game_id: UUID, master_id: UUID) -> None:
	_require_clean_session(session)
	game = await _require_master(session, game_id, master_id)
	game.status = "archived"
	await session.flush()

async def update_party_role(session: AsyncSession, game_id: UUID, target_user_id: UUID, master_id: UUID, role_in_game: str) -> Party:
	_require_clean_session(session)

	if role_in_game not in ("player", "assistant_dm", "banned"):
		raise errors.InvalidGameInput("Недопустимая роль участника")

	await _require_master(session, game_id, master_id)
	party = await _get_party(session, game_id, target_user_id, lock=True)

	if party is None:
		raise errors.PartyMemberNotFound("Участник не найден в этой игре")

	party.role_in_game = role_in_game
	await session.flush()
	return party

async def leave_game(session: AsyncSession, game_id: UUID, user_id: UUID) -> None:
	_require_clean_session(session)
	await _get_game(session, game_id, lock=True)
	party = await _get_party(session, game_id, user_id, lock=True)

	if party is None:
		raise errors.PartyMemberNotFound("Вы не состоите в этой игре")

	party.is_active = False
	await session.flush()

async def create_invite(session: AsyncSession, game_id: UUID, master_id: UUID, data: InviteCreate) -> Invite:
	_require_clean_session(session)
	await _require_master(session, game_id, master_id)
	now = datetime.now(timezone.utc)
	expires_at = data.expires_at if data.expires_at is not None else now + DEFAULT_INVITE_LIFETIME

	if expires_at <= now:
		raise errors.InvalidGameInput("Срок действия приглашения должен быть в будущем")

	invite = Invite(
		token=secrets.token_urlsafe(24),
		game_id=game_id,
		creator_id=master_id,
		expires_at=expires_at,
		uses_limit=data.uses_limit if data.uses_limit is not None else 1,
		uses_current=0,
		message=data.message,
	)
	session.add(invite)
	await session.flush()
	return invite

async def claim_invite(session: AsyncSession, token: str, user_id: UUID) -> Party:
	_require_clean_session(session)
	game_id = (await session.execute(select(Invite.game_id).where(Invite.token == token))).scalar_one_or_none()

	if game_id is None:
		raise errors.InviteNotFound("Приглашение не найдено")

	await _get_game(session, game_id, lock=True)
	statement = (
		select(Invite)
		.where(Invite.token == token)
		.options(lazyload("*"))
		.with_for_update()
		.execution_options(populate_existing=True)
	)
	invite = (await session.execute(statement)).scalar_one_or_none()

	if invite is None:
		raise errors.InviteNotFound("Приглашение не найдено")

	if invite.game_id != game_id:
		raise errors.GameStateConflict("Игра приглашения изменилась")

	now = datetime.now(timezone.utc)

	if invite.expires_at <= now or invite.uses_current >= invite.uses_limit:
		raise errors.InviteExpired("Приглашение больше не действует")

	party = await _get_party(session, game_id, user_id, lock=True)

	if party is not None and party.role_in_game == "banned":
		raise errors.GameAccessDenied("Доступ к этой игре заблокирован")

	if party is None:
		party = Party(game_id=game_id, user_id=user_id, role_in_game="player", is_active=True)
		session.add(party)
	else:
		party.is_active = True

	invite.uses_current += 1
	invite.claimed_by = user_id
	await session.flush()
	return party

# --------------------------------------------------------------------- #
# Заявки на вступление: подаёт игрок, решение принимает мастер (ТЗ §5)
# --------------------------------------------------------------------- #

#: Порядок вступления, при котором заявка допустима. «invite_only» и
#: «private» живут приглашениями; публичность карточки на это не влияет.
JOINABLE_PRIVACY_LEVELS = frozenset({"public", "friends_only"})

async def _get_join_request(session: AsyncSession, game_id: UUID, request_id: UUID, *, lock: bool = False) -> GameJoinRequest:
	statement = (
		select(GameJoinRequest)
		.where(GameJoinRequest.id == request_id, GameJoinRequest.game_id == game_id)
		.options(lazyload("*"))
		.execution_options(populate_existing=True)
	)

	if lock:
		statement = statement.with_for_update()

	request = (await session.execute(statement)).scalar_one_or_none()

	if request is None:
		raise errors.JoinRequestNotFound("Заявка на вступление не найдена")

	return request

async def create_join_request(session: AsyncSession, game_id: UUID, user_id: UUID, data: JoinRequestCreate) -> GameJoinRequest:
	"""Принять заявку игрока: вступление всё равно подтверждает мастер."""
	_require_clean_session(session)
	game = await _get_game(session, game_id, lock=True)

	if game.privacy_level not in JOINABLE_PRIVACY_LEVELS:
		raise errors.GameAccessDenied("В эту игру вступают только по приглашению")

	if game.status == "archived":
		raise errors.GameStateConflict("Архивированная игра не принимает заявки")

	party = await _get_party(session, game_id, user_id, lock=True)

	if party is not None and party.role_in_game == "banned":
		raise errors.GameAccessDenied("Доступ к этой игре заблокирован")

	if party is not None and party.is_active:
		raise errors.GameStateConflict("Вы уже состоите в этой игре")

	pending = (
		select(GameJoinRequest.id)
		.where(
			GameJoinRequest.game_id == game_id,
			GameJoinRequest.user_id == user_id,
			GameJoinRequest.status == "pending",
			)
		.limit(1)
	)

	if (await session.execute(pending)).scalar_one_or_none() is not None:
		raise errors.GameStateConflict("Заявка уже отправлена и ожидает решения")

	request = GameJoinRequest(game_id=game_id, user_id=user_id, message=data.message, status="pending")
	session.add(request)
	await session.flush()
	return request

async def cancel_join_request(session: AsyncSession, game_id: UUID, user_id: UUID) -> GameJoinRequest:
	"""Отозвать свою заявку: отзыв возможен до решения мастера."""
	_require_clean_session(session)
	await _get_game(session, game_id, lock=True)
	statement = (
		select(GameJoinRequest)
		.where(
			GameJoinRequest.game_id == game_id,
			GameJoinRequest.user_id == user_id,
			GameJoinRequest.status == "pending",
			)
		.options(lazyload("*"))
		.with_for_update()
		.execution_options(populate_existing=True)
	)
	request = (await session.execute(statement)).scalar_one_or_none()

	if request is None:
		raise errors.JoinRequestNotFound("Ваша заявка на вступление не найдена")

	request.status = "cancelled"
	request.decided_by = user_id
	request.decided_at = datetime.now(timezone.utc)
	await session.flush()
	return request

async def list_join_requests(session: AsyncSession, game_id: UUID, master_id: UUID, *, status: str | None = "pending") -> list[GameJoinRequest]:
	"""Список заявок игры: их видит только мастер."""
	_require_clean_session(session)
	await _require_master(session, game_id, master_id)
	statement = (
		select(GameJoinRequest)
		.where(GameJoinRequest.game_id == game_id)
		.options(lazyload("*"))
		.order_by(GameJoinRequest.created_at, GameJoinRequest.id)
		.execution_options(populate_existing=True)
	)

	if status is not None:
		statement = statement.where(GameJoinRequest.status == status)

	result = await session.execute(statement)
	return list(result.scalars().all())

async def decide_join_request(session: AsyncSession, game_id: UUID, request_id: UUID, master_id: UUID, *, accept: bool) -> GameJoinRequest:
	"""Подтвердить или отклонить заявку; подтверждение даёт вступление.

	Допуск персонажа остаётся отдельной операцией: здесь появляется только
	участие в игре, лист персонажа не создаётся и не меняется.
	"""
	_require_clean_session(session)
	await _require_master(session, game_id, master_id)
	request = await _get_join_request(session, game_id, request_id, lock=True)

	if request.status != "pending":
		raise errors.GameStateConflict("Заявка уже решена или отозвана")

	party = None

	if accept:
		party = await _get_party(session, game_id, request.user_id, lock=True)

		if party is not None and party.role_in_game == "banned":
			raise errors.GameAccessDenied("Доступ к этой игре заблокирован")

	request.status = "accepted" if accept else "rejected"
	request.decided_by = master_id
	request.decided_at = datetime.now(timezone.utc)

	if accept and party is None:
		session.add(
			Party(game_id=game_id, user_id=request.user_id, role_in_game="player", is_active=True)
		)
	elif accept:
		party.is_active = True

	await session.flush()
	return request

# --------------------------------------------------------------------- #
# Передача мастерства: предлагает мастер, подтверждает получатель (ТЗ §6.1)
# --------------------------------------------------------------------- #

async def _get_master_transfer(session: AsyncSession, game_id: UUID, transfer_id: UUID, *, lock: bool = False) -> MasterTransfer:
	statement = (
		select(MasterTransfer)
		.where(MasterTransfer.id == transfer_id, MasterTransfer.game_id == game_id)
		.options(lazyload("*"))
		.execution_options(populate_existing=True)
	)

	if lock:
		statement = statement.with_for_update()

	transfer = (await session.execute(statement)).scalar_one_or_none()

	if transfer is None:
		raise errors.MasterTransferNotFound("Предложение передать мастерство не найдено")

	return transfer

async def offer_master_transfer(session: AsyncSession, game_id: UUID, master_id: UUID,
	data: MasterTransferOffer) -> MasterTransfer:
	"""Предложить передать мастерство. Согласие получателя — отдельный шаг."""
	_require_clean_session(session)
	game = await _require_master(session, game_id, master_id)

	if game.status == "archived":
		raise errors.GameStateConflict("Архивированную игру нельзя передавать")

	if data.to_user_id == master_id:
		raise errors.InvalidGameInput("Нельзя передать мастерство самому себе")

	receiver = await _get_party(session, game_id, data.to_user_id, lock=True)

	if receiver is None or not receiver.is_active:
		raise errors.PartyMemberNotFound("Получатель не состоит в этой игре")

	if receiver.role_in_game == "banned":
		raise errors.GameAccessDenied("Забаненному участнику мастерство не передаётся")

	now = datetime.now(timezone.utc)
	expires_at = data.expires_at if data.expires_at is not None else now + DEFAULT_TRANSFER_LIFETIME

	if expires_at <= now:
		raise errors.InvalidGameInput("Срок согласия на передачу должен быть в будущем")

	pending = (
		select(MasterTransfer.id)
		.where(
			MasterTransfer.game_id == game_id,
			MasterTransfer.status == "pending",
			MasterTransfer.expires_at > now,
		)
		.limit(1)
	)

	if (await session.execute(pending)).scalar_one_or_none() is not None:
		raise errors.GameStateConflict("Для этой игры уже есть неоткрытое предложение передачи")

	transfer = MasterTransfer(
		game_id=game_id,
		from_user_id=master_id,
		to_user_id=data.to_user_id,
		status="pending",
		expires_at=expires_at,
	)
	session.add(transfer)
	await session.flush()
	return transfer

async def list_master_transfers(session: AsyncSession, game_id: UUID, master_id: UUID) -> list[MasterTransfer]:
	"""Все предложения передачи игры: их видит только действующий мастер."""
	_require_clean_session(session)
	await _require_master(session, game_id, master_id)
	statement = (
		select(MasterTransfer)
		.where(MasterTransfer.game_id == game_id)
		.options(lazyload("*"))
		.order_by(MasterTransfer.created_at, MasterTransfer.id)
		.execution_options(populate_existing=True)
	)
	result = await session.execute(statement)
	return list(result.scalars().all())

async def list_incoming_master_transfers(session: AsyncSession, user_id: UUID) -> list[MasterTransfer]:
	"""Неоткрытые предложения, адресованные этому пользователю.

	Получатель ещё не мастер, поэтому список игры ему недоступен: входящие
	нужно показывать отдельной выдачей, иначе согласие не на что дать.
	"""
	_require_clean_session(session)
	statement = (
		select(MasterTransfer)
		.where(
			MasterTransfer.to_user_id == user_id,
			MasterTransfer.status == "pending",
			MasterTransfer.expires_at > datetime.now(timezone.utc),
			)
		.options(lazyload("*"))
		.order_by(MasterTransfer.created_at, MasterTransfer.id)
		.execution_options(populate_existing=True)
	)
	result = await session.execute(statement)
	return list(result.scalars().all())

async def cancel_master_transfer(session: AsyncSession, game_id: UUID, transfer_id: UUID,
	master_id: UUID) -> MasterTransfer:
	"""Отозвать своё предложение до согласия получателя."""
	_require_clean_session(session)
	await _require_master(session, game_id, master_id)
	transfer = await _get_master_transfer(session, game_id, transfer_id, lock=True)

	if transfer.status != "pending":
		raise errors.GameStateConflict("Предложение передачи уже закрыто")

	transfer.status = "cancelled"
	transfer.decided_at = datetime.now(timezone.utc)
	await session.flush()
	return transfer

async def decide_master_transfer(session: AsyncSession, game_id: UUID, transfer_id: UUID,
	user_id: UUID, *, accept: bool) -> MasterTransfer:
	"""Согласиться или отказаться; согласие передаёт мастерство.

	Действующий мастер переключается только здесь: до согласия у игры ровно
	один мастер и предложение ни на что не влияет. Истёкшее срок предложение
	закрывается как expired и не может закрепить мастерство задним числом.
	"""
	_require_clean_session(session)
	game = await _get_game(session, game_id, lock=True)
	transfer = await _get_master_transfer(session, game_id, transfer_id, lock=True)

	if transfer.to_user_id != user_id:
		raise errors.GameAccessDenied("Решать может только получатель предложения")

	if transfer.status != "pending":
		raise errors.GameStateConflict("Предложение передачи уже закрыто")

	now = datetime.now(timezone.utc)

	if transfer.expires_at <= now:
		raise errors.GameStateConflict("Срок согласия на передачу истёк")

	if not accept:
		transfer.status = "rejected"
		transfer.decided_at = now
		await session.flush()
		return transfer

	transfer.status = "accepted"
	transfer.decided_at = now
	game.master_id = user_id
	await session.flush()
	return transfer

async def is_game_master(session: AsyncSession, game_id: UUID, user_id: UUID) -> bool:
	"""Проверить, что пользователь — действующий мастер игры."""
	_require_clean_session(session)
	statement = select(Game.master_id).where(Game.id == game_id)
	master_id = (await session.execute(statement)).scalar_one_or_none()
	return master_id is not None and master_id == user_id


# --------------------------------------------------------------------- #
# Временное управление: выдача, отзыв, истечение срока (ТЗ §6.2)
# --------------------------------------------------------------------- #

async def _close_expired_object_controls(session: AsyncSession, *, sheet_id: UUID) -> None:
	"""Закрыть истёкшие active-выдачи листа перед новой выдачей.

	ТЗ §6.2: «назначить срок». Истёкшее время не может действовать задним
	числом, а частичный уникальный индекс не различает статус по сроку,
	поэтому просроченную выдачу нужно закрыть до проверки занятого объекта.
	"""
	now = datetime.now(timezone.utc)
	await session.execute(
		update(GameObjectControl)
		.where(
			GameObjectControl.sheet_id == sheet_id,
			GameObjectControl.status == "active",
			GameObjectControl.expires_at <= now,
		)
		.values(status="expired", ended_at=now),
	)
	await session.flush()


async def _get_object_control(
	session: AsyncSession, game_id: UUID, control_id: UUID, *, lock: bool = False,
) -> GameObjectControl:
	statement = (
		select(GameObjectControl)
		.where(GameObjectControl.id == control_id, GameObjectControl.game_id == game_id)
		.options(lazyload("*"))
		.execution_options(populate_existing=True)
	)
	if lock:
		statement = statement.with_for_update()
	control = (await session.execute(statement)).scalar_one_or_none()
	if control is None:
		raise errors.ObjectControlNotFound("Выдача временного управления не найдена")
	return control


async def grant_object_control(
	session: AsyncSession, game_id: UUID, master_id: UUID, data: ObjectControlGrant,
) -> GameObjectControl:
	"""Выдать временное управление листом персонажа или НПС.

	ТЗ: «Мастер управляет любым персонажем и может временно передать
	персонажа или НПС другому игроку, назначить срок и отозвать доступ.
	У одного персонажа одновременно один управляющий».
	"""
	_require_clean_session(session)
	await _require_master(session, game_id, master_id)

	if data.controller_id == master_id:
		raise errors.InvalidGameInput("Мастер и так управляет любым персонажем")

	now = datetime.now(timezone.utc)
	expires_at = data.expires_at if data.expires_at is not None else now + DEFAULT_CONTROL_LIFETIME

	if expires_at <= now:
		raise errors.InvalidGameInput("Срок управления должен быть в будущем")

	# Лист должен принадлежать этой игре.
	sheet = (
		await session.execute(
			select(CharacterSheet.id)
			.where(CharacterSheet.id == data.sheet_id, CharacterSheet.game_id == game_id)
		)
	).scalar_one_or_none()
	if sheet is None:
		raise errors.CharacterSheetNotFound("Лист персонажа этой игры не найден")

	# Управляющий — активный участник.
	controller = await _get_party(session, game_id, data.controller_id, lock=True)
	if controller is None or not controller.is_active:
		raise errors.PartyMemberNotFound("Управляющий не состоит в этой игре")
	if controller.role_in_game == "banned":
		raise errors.GameAccessDenied("Забаненному участнику управление не выдаётся")

	# Закрыть истёкшие active-выдачи этого листа.
	await _close_expired_object_controls(session, sheet_id=data.sheet_id)

	# Уникальный индекс: один active на лист.
	active = (
		await session.execute(
			select(GameObjectControl.id)
			.where(GameObjectControl.sheet_id == data.sheet_id, GameObjectControl.status == "active")
			.limit(1)
		)
	).scalar_one_or_none()
	if active is not None:
		raise errors.GameStateConflict("У этого объекта уже есть действующий управляющий")

	control = GameObjectControl(
		game_id=game_id,
		sheet_id=data.sheet_id,
		granted_by_id=master_id,
		controller_id=data.controller_id,
		status="active",
		expires_at=expires_at,
	)
	session.add(control)
	await session.flush()
	return control


async def list_object_controls(
	session: AsyncSession, game_id: UUID, master_id: UUID,
) -> list[GameObjectControl]:
	"""Все выдачи управления игры: их видит только действующий мастер.

	История возвращается как есть, включая просроченные active-записи:
	выдача закрывается в изменяющей операции, а не при чтении.
	"""
	_require_clean_session(session)
	await _require_master(session, game_id, master_id)
	statement = (
		select(GameObjectControl)
		.where(GameObjectControl.game_id == game_id)
		.options(lazyload("*"))
		.order_by(GameObjectControl.created_at, GameObjectControl.id)
		.execution_options(populate_existing=True)
	)
	result = await session.execute(statement)
	return list(result.scalars().all())


async def list_controlled_objects(session: AsyncSession, user_id: UUID) -> list[GameObjectControl]:
	"""Объекты, которыми пользователь управляет прямо сейчас.

	ТЗ: «один игрок может управлять несколькими объектами». Просроченная
	выдача недействующая, даже если её статус ещё не закрыт.
	"""
	_require_clean_session(session)
	statement = (
		select(GameObjectControl)
		.where(
			GameObjectControl.controller_id == user_id,
			GameObjectControl.status == "active",
			GameObjectControl.expires_at > datetime.now(timezone.utc),
		)
		.options(lazyload("*"))
		.order_by(GameObjectControl.created_at, GameObjectControl.id)
		.execution_options(populate_existing=True)
	)
	result = await session.execute(statement)
	return list(result.scalars().all())


async def revoke_object_control(
	session: AsyncSession, game_id: UUID, control_id: UUID, master_id: UUID,
) -> GameObjectControl:
	"""Отозвать выдачу до истечения срока."""
	_require_clean_session(session)
	await _require_master(session, game_id, master_id)
	control = await _get_object_control(session, game_id, control_id, lock=True)

	if control.status != "active":
		raise errors.GameStateConflict("Выдача уже закрыта")

	control.status = "revoked"
	control.ended_at = datetime.now(timezone.utc)
	await session.flush()
	return control


async def is_object_controller(
	session: AsyncSession, sheet_id: UUID, user_id: UUID,
) -> bool:
	"""Проверить, что пользователь — активный управляющий листа."""
	now = datetime.now(timezone.utc)
	statement = select(GameObjectControl.id).where(
		GameObjectControl.sheet_id == sheet_id,
		GameObjectControl.controller_id == user_id,
		GameObjectControl.status == "active",
		GameObjectControl.expires_at > now,
	)
	return (await session.execute(statement)).scalar_one_or_none() is not None


async def _cancel_pending_proposals(session: AsyncSession, game_id: UUID) -> int:
	"""Отменить неподтверждённые межсессионные предложения игры (ТЗ §6.1).

	Отмена — не решение мастера: `decided_by` остаётся пустым. Заявки на
	вступление и передача мастерства здесь не трогаются: они переносимые.
	"""
	result = await session.execute(
		update(GameSheetProposal)
		.where(
			GameSheetProposal.game_id == game_id,
			GameSheetProposal.status == "pending",
		)
		.values(status="cancelled", decided_at=datetime.now(timezone.utc))
		.execution_options(synchronize_session=False)
	)
	return result.rowcount or 0


async def start_session(session: AsyncSession, game_id: UUID, master_id: UUID, data: SessionCreate) -> GameSession:
	_require_clean_session(session)
	await _require_master(session, game_id, master_id)
	statement = select(GameSession.id).where(GameSession.game_id == game_id, GameSession.is_active.is_(True)).limit(1)

	if (await session.execute(statement)).scalar_one_or_none() is not None:
		raise errors.GameStateConflict("В этой игре уже есть активная сессия")

	game_session = GameSession(game_id=game_id, is_active=True, **data.model_dump())
	session.add(game_session)
	await session.flush()
	# ТЗ §6.1: неподтверждённые межсессионные предложения отменяются при
	# начале следующей сессии. Переносимые игровые запросы не затрагиваются.
	await _cancel_pending_proposals(session, game_id)
	return game_session

async def list_sessions(session: AsyncSession, game_id: UUID, user_id: UUID) -> list[GameSession]:
	await get_game(session, game_id, user_id)
	statement = (
		select(GameSession)
		.where(GameSession.game_id == game_id)
		.options(lazyload("*"))
		.order_by(GameSession.start_time.desc(), GameSession.id)
		.execution_options(populate_existing=True)
	)
	result = await session.execute(statement)
	return list(result.scalars().all())

async def get_active_session(session: AsyncSession, game_id: UUID, user_id: UUID) -> GameSession:
	await get_game(session, game_id, user_id)
	statement = (
		select(GameSession)
		.where(GameSession.game_id == game_id, GameSession.is_active.is_(True))
		.options(lazyload("*"))
		.execution_options(populate_existing=True)
	)
	game_session = (await session.execute(statement)).scalar_one_or_none()

	if game_session is None:
		raise errors.GameSessionNotFound("Активная сессия не найдена")

	return game_session

async def _get_owned_session(session: AsyncSession, session_id: UUID, master_id: UUID) -> GameSession:
	game_id = (await session.execute(select(GameSession.game_id).where(GameSession.id == session_id))).scalar_one_or_none()

	if game_id is None:
		raise errors.GameSessionNotFound("Сессия не найдена")

	await _require_master(session, game_id, master_id)
	statement = (
		select(GameSession)
		.where(GameSession.id == session_id)
		.options(lazyload("*"))
		.with_for_update()
		.execution_options(populate_existing=True)
	)
	game_session = (await session.execute(statement)).scalar_one_or_none()

	if game_session is None:
		raise errors.GameSessionNotFound("Сессия не найдена")

	if game_session.game_id != game_id:
		raise errors.GameStateConflict("Игра сессии изменилась")

	return game_session

async def update_session(session: AsyncSession, session_id: UUID, master_id: UUID, data: SessionUpdate) -> GameSession:
	_require_clean_session(session)
	game_session = await _get_owned_session(session, session_id, master_id)

	for name, value in data.model_dump(exclude_unset=True).items():
		setattr(game_session, name, value)

	await session.flush()
	return game_session

async def end_session(session: AsyncSession, session_id: UUID, master_id: UUID) -> GameSession:
	_require_clean_session(session)
	game_session = await _get_owned_session(session, session_id, master_id)

	if game_session.is_active:
		game_session.is_active = False
		game_session.end_time = datetime.now(timezone.utc)
		await session.flush()

	return game_session