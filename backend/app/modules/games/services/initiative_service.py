# backend/app/modules/games/services/initiative_service.py

"""Хранение и ручное переключение очереди без правил конкретной системы.

Переданный порядок сохраняется как есть.
Тип порядка (ТЗ §6.4) определяет, как продвигается ход: последовательно по
участникам, групповыми фазами или одним одновременным окном на раунд.
Неоткрытое окно реакции приостанавливает продвижение до решения мастера.
Выполняет flush, но не commit и не rollback.
"""

from __future__ import annotations
from copy import deepcopy
from math import isfinite
from uuid import UUID
from pydantic import ValidationError
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import lazyload
from backend.app.modules.games import errors
from backend.app.modules.games.models.combat import ORDER_MODES
from backend.app.modules.games.models.lobby import InitiativeTracker
from backend.app.modules.games.schemas.game_state import DB_INT_MAX, TurnOrderCreate
from backend.app.modules.games.services import game_state_access as access
from backend.app.modules.games.services import reaction_service


async def _get_tracker(session: AsyncSession, session_id: UUID, *, lock: bool = False) -> InitiativeTracker | None:
	statement = (
		select(InitiativeTracker)
		.where(InitiativeTracker.session_id == session_id)
		.options(lazyload("*"))
		.execution_options(populate_existing=True)
	)

	if lock:
		statement = statement.with_for_update()

	return (await session.execute(statement)).scalar_one_or_none()

def _validate_tracker(tracker: InitiativeTracker) -> list[dict]:
	order = tracker.turn_order_json

	if not isinstance(order, list) or any(not isinstance(item, dict) for item in order):
		raise errors.GameStateConflict("Сохранённая очередь ходов некорректна")

	if type(tracker.current_index) is not int or type(tracker.round_number) is not int:
		raise errors.GameStateConflict("Сохранённое положение очереди некорректно")

	if tracker.order_mode not in ORDER_MODES:
		raise errors.GameStateConflict("Сохранённый тип боевого порядка некорректен")

	if not 1 <= tracker.round_number <= DB_INT_MAX:
		raise errors.GameStateConflict("Сохранённый номер раунда некорректен")

	if order and not 0 <= tracker.current_index < len(order):
		raise errors.GameStateConflict("Текущий ход находится за пределами очереди")

	if not order and tracker.current_index != 0:
		raise errors.GameStateConflict("Положение пустой очереди некорректно")

	if tracker.order_mode == "simultaneous" and tracker.current_index != 0:
		raise errors.GameStateConflict("В одновременном порядке ход не переключается по участнику")

	return order

def _validate_entries(entries: list[dict], order_mode: str) -> list[dict]:
	if order_mode not in ORDER_MODES:
		raise errors.InvalidGameInput("Неизвестный тип боевого порядка")

	if order_mode != "grouped":
		return entries

	# Групповая фаза: каждый участник обязан отнести себя к группе, иначе
	# сервер не сможет определить границу фазы. Группа идёт одним блоком:
	# повтор группы после другой фазы сделал бы порядок неоднозначным.
	seen: set[str] = set()
	previous: str | None = None

	for item in entries:
		group = item.get("group")

		if not isinstance(group, str) or not group.strip():
			raise errors.InvalidGameInput("В групповом порядке у каждого участника указана группа")

		if group != previous:
			if group in seen:
				raise errors.InvalidGameInput("Группа в порядке ходов должна идти одним блоком")

			seen.add(group)
			previous = group

	return entries

def _group_of(item: dict) -> str | None:
	group = item.get("group")
	return group if isinstance(group, str) else None

async def _require_no_pending_reaction(session: AsyncSession, session_id: UUID) -> None:
	window = await reaction_service.pending_window(session, session_id)

	if window is not None:
		raise errors.GameStateConflict(
			f"Действие приостановлено реакцией «{window.reactor}»: сначала решите окно реакции"
		)

def _public_entry(item: dict) -> dict:
	name = item.get("name")
	initiative = item.get("initiative")

	if not isinstance(name, str):
		name = None

	if type(initiative) not in (int, float):
		initiative = None
	elif isinstance(initiative, float) and not isfinite(initiative):
		initiative = None

	return {"name": name, "initiative": initiative}

async def get_combat_state(session: AsyncSession, session_id: UUID, viewer_id: UUID) -> dict:
	context = await access.get_session_context(session, session_id, viewer_id)
	tracker = await _get_tracker(session, session_id)

	if tracker is None:
		return {
			"session_id": session_id,
			"session_active": context.game_session.is_active,
			"combat_active": False,
			"order_mode": None,
			"turn_order": [],
			"current_index": None,
			"round_number": None,
			"pending_reaction": None,
		}

	order = _validate_tracker(tracker)
	pending = await reaction_service.pending_window(session, session_id)
	return {
		"session_id": session_id,
		"session_active": context.game_session.is_active,
		"combat_active": tracker.is_active,
		"order_mode": tracker.order_mode,
		"turn_order": [_public_entry(item) for item in order],
		"current_index": tracker.current_index if order else None,
		"round_number": tracker.round_number,
		"pending_reaction": (
			{
				"id": pending.id,
				"reactor": pending.reactor,
				"trigger": pending.trigger,
			}
			if pending is not None
			else None
		),
	}

async def start_combat(session: AsyncSession, session_id: UUID, master_id: UUID, combatants: list[dict],
		order_mode: str = "sequential") -> InitiativeTracker:
	await access.get_session_context(session, session_id, master_id, write=True, master_only=True, require_active=True)

	try:
		prepared = TurnOrderCreate(entries=combatants)
	except ValidationError as error:
		raise errors.InvalidGameInput("Передайте непустую очередь из JSON-объектов допустимого размера") from error

	entries = _validate_entries([deepcopy(item) for item in prepared.entries], order_mode)

	if await _get_tracker(session, session_id, lock=True) is not None:
		raise errors.GameStateConflict("Для этой сессии уже сохранена очередь ходов")

	tracker = InitiativeTracker(
		session_id=session_id,
		turn_order_json=entries,
		order_mode=order_mode,
		current_index=0,
		round_number=1,
		is_active=True,
	)
	session.add(tracker)
	await session.flush()
	return tracker

async def next_turn(session: AsyncSession, session_id: UUID, master_id: UUID) -> InitiativeTracker:
	await access.get_session_context(session, session_id, master_id, write=True, master_only=True, require_active=True)
	await _require_no_pending_reaction(session, session_id)
	tracker = await _get_tracker(session, session_id, lock=True)

	if tracker is None:
		raise errors.GameNotFound("Очередь ходов не найдена")

	order = _validate_tracker(tracker)

	if not tracker.is_active:
		raise errors.GameStateConflict("Очередь ходов неактивна")

	if not order:
		raise errors.GameStateConflict("Очередь ходов пуста")

	next_index = tracker.current_index + 1
	next_round = tracker.round_number

	if next_round >= DB_INT_MAX:
		raise errors.GameStateConflict("Достигнут предел хранения номера раунда")

	if tracker.order_mode == "simultaneous":
		# Одновременные заявки: все участники действуют в одном окне раунда.
		next_index = 0
		next_round += 1
	elif tracker.order_mode == "grouped":
		current_group = _group_of(order[tracker.current_index])
		next_index = None

		for index in range(tracker.current_index + 1, len(order)):
			if _group_of(order[index]) != current_group:
				next_index = index
				break

		if next_index is None:
			next_index = 0
			next_round += 1
	elif next_index >= len(order):
		next_index = 0
		next_round += 1

	tracker.current_index = next_index
	tracker.round_number = next_round
	await session.flush()
	return tracker

async def add_combatant(session: AsyncSession, session_id: UUID, master_id: UUID, entry: dict,
		position: int | None = None) -> InitiativeTracker:
	"""Добавить участника без сброса текущего хода (ТЗ §6.4)."""
	await access.get_session_context(session, session_id, master_id, write=True, master_only=True, require_active=True)
	tracker = await _get_tracker(session, session_id, lock=True)

	if tracker is None:
		raise errors.GameNotFound("Очередь ходов не найдена")

	order = deepcopy(_validate_tracker(tracker))

	if not tracker.is_active:
		raise errors.GameStateConflict("Очередь ходов неактивна")

	try:
		prepared = TurnOrderCreate(entries=[entry])
	except ValidationError as error:
		raise errors.InvalidGameInput("Передайте участника как JSON-объект допустимого размера") from error

	new_entry = deepcopy(prepared.entries[0])

	if len(order) >= 1000:
		raise errors.GameStateConflict("Очередь ходов уже содержит предел участников")

	if position is None or position > len(order):
		position = len(order)

	order.insert(position, new_entry)
	_validate_entries(order, tracker.order_mode)

	if tracker.order_mode == "simultaneous":
		# Все участники раунда действуют в одном окне: ход не переключается.
		tracker.current_index = 0
	elif position <= tracker.current_index:
		# Текущий участник остаётся тем же: его индекс сдвигается вместе с ним.
		tracker.current_index += 1

	tracker.turn_order_json = order
	await session.flush()
	return tracker

async def replace_order(session: AsyncSession, session_id: UUID, master_id: UUID,
		entries: list[dict]) -> InitiativeTracker:
	"""Новый порядок ходов; текущий участник сохраняется, если остался."""
	await access.get_session_context(session, session_id, master_id, write=True, master_only=True, require_active=True)
	tracker = await _get_tracker(session, session_id, lock=True)

	if tracker is None:
		raise errors.GameNotFound("Очередь ходов не найдена")

	order = _validate_tracker(tracker)

	if not tracker.is_active:
		raise errors.GameStateConflict("Очередь ходов неактивна")

	try:
		prepared = TurnOrderCreate(entries=entries)
	except ValidationError as error:
		raise errors.InvalidGameInput("Передайте непустую очередь из JSON-объектов допустимого размера") from error

	new_order = _validate_entries([deepcopy(item) for item in prepared.entries], tracker.order_mode)
	current_name = order[tracker.current_index].get("name") if order else None
	current_index = 0

	if isinstance(current_name, str):
		for index, item in enumerate(new_order):
			if item.get("name") == current_name:
				current_index = index
				break

	tracker.turn_order_json = new_order
	tracker.current_index = current_index
	await session.flush()
	return tracker

async def end_combat(session: AsyncSession, session_id: UUID, master_id: UUID) -> None:
	await access.get_session_context(session, session_id, master_id, write=True, master_only=True)
	tracker = await _get_tracker(session, session_id, lock=True)

	if tracker is None:
		raise errors.GameNotFound("Очередь ходов не найдена")

	# Завершение боя снимает паузу: неоткрытые окна не переживают бой.
	await reaction_service.cancel_pending(session, session_id, master_id)
	await session.delete(tracker)
	await session.flush()