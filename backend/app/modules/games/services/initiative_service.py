# backend/app/modules/games/services/initiative_service.py

"""Хранение и ручное переключение очереди без правил конкретной системы.

Порядок задаёт мастер либо его рассчитывает сервер по инициативе участников
(ТЗ §6.4): при расчёте очередь упорядочивается по убыванию, а не берётся в
том виде, в каком её перечислил клиент. Тип порядка (ТЗ §6.4) определяет, как
продвигается ход: последовательно по участникам, групповыми фазами или одним
одновременным окном на раунд. Неоткрытое окно реакции приостанавливает
продвижение до решения мастера.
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
from backend.app.modules.characters.models import CharacterSheet
from backend.app.modules.characters.services import effect_service
from backend.app.modules.game_systems.rules.check_engine import CheckRequest, CheckResolutionError, resolve_check
from backend.app.modules.game_systems.schemas.game_rules import SheetState
from backend.app.modules.games import errors
from backend.app.modules.games.models.combat import ORDER_MODES
from backend.app.modules.games.models.lobby import DiceRoll, InitiativeTracker
from backend.app.modules.games.schemas.combat import ORDER_SORTS
from backend.app.modules.games.schemas.game_state import DB_INT_MAX, TurnOrderCreate
from backend.app.modules.games.services import check_service
from backend.app.modules.games.services import game_state_access as access
from backend.app.modules.games.services import reaction_service

# Код события «конец раунда»: им помечается снятие по end_events в журнале.
ROUND_END_EVENT = "round_end"

# Границы конкретного хода (ТЗ §6.4): эффекты с этими кодами в end_events
# снимаются, а длительность в ходах двигается только у участника хода.
TURN_START_EVENT = "turn_start"
TURN_END_EVENT = "turn_end"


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

def _sheet_id_of(item: dict) -> UUID | None:
	"""Игровой лист участника боя: по нему событие раунда двигает эффекты.

	Ключ необязателен: НПС и прочие участники не имеют листа. Переданный не
	UUID ключ отклоняется, иначе очередь хранила бы значение, по которому
	эффекты потом не находятся.
	"""
	value = item.get("character_sheet_id")

	if value is None:
		return None

	if not isinstance(value, str):
		raise errors.InvalidGameInput("Идентификатор листа участника должен быть строкой UUID")

	try:
		return UUID(value)
	except ValueError as error:
		raise errors.InvalidGameInput("Идентификатор листа участника должен быть UUID") from error

def _validate_entries(entries: list[dict], order_mode: str) -> list[dict]:
	if order_mode not in ORDER_MODES:
		raise errors.InvalidGameInput("Неизвестный тип боевого порядка")

	for item in entries:
		_sheet_id_of(item)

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

def _initiative_value(item: dict) -> int | float | None:
	"""Инициатива участника: только конечное число, иначе значения нет."""
	value = item.get("initiative")

	if type(value) not in (int, float):
		return None

	if isinstance(value, float) and not isfinite(value):
		return None

	return value

def _initiative_rank(item: dict) -> tuple[int, float]:
	"""Ключ расчёта: больше инициатива — раньше ход, без неё — в конец фазы."""
	value = _initiative_value(item)
	return (0, -float(value)) if value is not None else (1, 0.0)

def sort_by_initiative(entries: list[dict], order_mode: str) -> list[dict]:
	"""Расчёт порядка сервером: по убыванию инициативы (ТЗ §6.4).

	Сортировка устойчива: при равной инициативе сохраняется перечисленный
	мастером порядок, поэтому расчёт воспроизводим. Участники без инициативы
	идут в конец. В групповом порядке фазы остаются блоками, а расчёт идёт
	внутри каждой фазы: менять местами фазы сервер не вправе.
	"""
	if order_mode != "grouped":
		return sorted(entries, key=_initiative_rank)

	result: list[dict] = []
	block: list[dict] = []
	block_group: str | None = None

	for item in entries:
		group = _group_of(item)

		if block and group != block_group:
			result.extend(sorted(block, key=_initiative_rank))
			block = []

		block_group = group
		block.append(item)

	if block:
		result.extend(sorted(block, key=_initiative_rank))

	return result

def _group_of(item: dict) -> str | None:
	group = item.get("group")
	return group if isinstance(group, str) else None

def _group_entries(order: list[dict], group: str | None) -> list[dict]:
	"""Участники одной фазы: группа идёт в очереди одним блоком."""
	if group is None:
		return []

	return [item for item in order if _group_of(item) == group]

def _first_turn_entries(order: list[dict], order_mode: str) -> list[dict]:
	"""Кто начинает бой: у одновременных заявок отдельных ходов нет."""
	if not order or order_mode == "simultaneous":
		return []

	if order_mode == "grouped":
		return _group_entries(order, _group_of(order[0]))

	return [order[0]]

async def _require_no_pending_reaction(session: AsyncSession, session_id: UUID) -> None:
	window = await reaction_service.pending_window(session, session_id)

	if window is not None:
		raise errors.GameStateConflict(
			f"Действие приостановлено реакцией «{window.reactor}»: сначала решите окно реакции"
		)

def _public_entry(item: dict) -> dict:
	name = item.get("name")

	if not isinstance(name, str):
		name = None

	return {"name": name, "initiative": _initiative_value(item)}

async def get_combat_state(session: AsyncSession, session_id: UUID, user_id: UUID) -> dict | None:
	"""Вернуть состояние очереди для клиента.

	Отсутствующая или завершённая очередь даёт `None` — клиент не показывает
	панель инициативы, а не получает пустую таблицу.
	"""
	viewer_id = user_id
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
			"round_duration_seconds": None,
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
		"round_duration_seconds": tracker.round_duration_seconds,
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

async def _sheets_of(session: AsyncSession, entries: list[dict]) -> list[CharacterSheet]:
	"""Игровые листы перечисленных участников без повторов.

	Ключ `character_sheet_id` необязателен: НПС и прочие участники листа не
	имеют. Один лист в группе не тикает дважды.
	"""
	sheet_ids = {
		sheet_id
		for sheet_id in (_sheet_id_of(item) for item in entries)
		if sheet_id is not None
	}

	if not sheet_ids:
		return []

	return list(
		(
			await session.execute(
				select(CharacterSheet).where(CharacterSheet.id.in_(sheet_ids)).options(lazyload("*"))
			)
		).scalars().all()
	)

async def _tick_round_effects(session: AsyncSession, order: list[dict],
		round_seconds: int | None = None) -> None:
	"""Событие раунда: сдвинуть длительность эффектов участников очереди.

	Тик ограничен участниками этого боя и их игровыми листами: чужие листы и
	прочие цели эффекта не затрагиваются. Пропавший лист пропускается: бой не
	вправе снимать эффект цели, которая удалена. Если у раунда задана
	длительность, время идёт и по игровым часам: длительность в секундах,
	минутах и часах двигает счётчик игрового времени (ТЗ §6.4).
	"""
	for sheet in await _sheets_of(session, order):
		await effect_service.tick_rounds(session, sheet, event_code=ROUND_END_EVENT)

		if round_seconds:
			await effect_service.tick_game_time(session, sheet, round_seconds)

async def _tick_turn_effects(session: AsyncSession, entries: list[dict], event_code: str) -> None:
	"""Граница хода: сдвинуть длительность эффектов участника (ТЗ §6.4).

	Событие касается только тех, чей ход начинается или заканчивается: чужой
	лист и эффект другого участника боя не затрагиваются.
	"""
	for sheet in await _sheets_of(session, entries):
		await effect_service.tick_turns(session, sheet, event_code=event_code)

async def _roll_initiative(session: AsyncSession, session_id: UUID, context: access.GameStateContext,
		master_id: UUID, entries: list[dict], modifier: str | None) -> list[dict]:
	"""Бросок инициативы по правилам системы (ТЗ §6.4): порядок определяет система.

	Кубики считает общее вычислительное ядро (ТЗ §10) по закреплённой публикации
	правил — тот же исполнитель, что обслуживает проверки за игровым столом, —
	а результат каждого броска сохраняется в журнал бросков сессии. Вмешательство
	мастера: участники без игрового листа (НПС и прочие) сохраняют значение,
	заданное мастером; модификатор броска — ссылка показателя профиля, а не число.
	"""
	if context.game.rules_version_id is None:
		raise errors.GameStateConflict("За игрой не закреплена публикация правил")

	reference = modifier.strip() if isinstance(modifier, str) else None
	modifiers = (reference,) if reference else ()
	profile = await check_service._load_profile(session, context.game.rules_version_id)

	for entry in entries:
		sheet_id = _sheet_id_of(entry)

		if sheet_id is None:
			# Без листа инициативу задаёт мастер: система за НПС не бросает.
			continue

		sheet = (
			await session.execute(
				select(CharacterSheet)
				.where(CharacterSheet.id == sheet_id, CharacterSheet.game_id == context.game.id)
				.options(lazyload("*"))
				.execution_options(populate_existing=True)
			)
		).scalar_one_or_none()

		if sheet is None:
			raise errors.GameStateConflict("Лист участника не найден в этой игре")

		# Числовое состояние проверяется первым: у никогда не инициализированного
		# листа обе привязки пусты, и это не «другая публикация», а отсутствие состояния.
		if sheet.state_json is None:
			raise errors.GameStateConflict("У листа персонажа участника ещё нет числового состояния")

		if sheet.state_rules_version_id != context.game.rules_version_id:
			raise errors.GameStateConflict("Состояние листа участника относится к другой публикации правил")

		try:
			request = CheckRequest.build(dice=None, modifiers=modifiers)
			outcome = resolve_check(profile, SheetState.model_validate(sheet.state_json), request)
		except CheckResolutionError as error:
			raise errors.InvalidGameInput(str(error)) from error
		except ValueError as error:
			raise errors.GameStateConflict("Состояние листа не удаётся пересчитать по закреплённым правилам") from error

		entry["initiative"] = outcome.total
		session.add(DiceRoll(
			session_id=session_id,
			roller_id=master_id,
			party_id=sheet.party_id,
			npc_id=None,
			formula=outcome.resolved_formula,
			result_total=outcome.total,
			individual_results=list(outcome.individual_results),
			advantage=None,
			is_gm_hidden=False,
			context_type="initiative",
			context_target_id=sheet.id,
		))

	return entries

async def start_combat(session: AsyncSession, session_id: UUID, master_id: UUID, combatants: list[dict],
		order_mode: str = "sequential", round_duration_seconds: int | None = None,
		order_sort: str = "manual", roll_initiative: bool = False,
		initiative_modifier: str | None = None) -> InitiativeTracker:
	"""Начать бой: порядок берётся от мастера или рассчитывается по инициативе.

	По ТЗ §6.4 порядок определяет система с вмешательством мастера: ``manual``
	сохраняет перечисление мастера как есть, ``initiative`` упорядочивает
	участников сервер. При ``roll_initiative`` сервер бросает инициативу
	участников с игровыми листами по закреплённой публикации правил (ТЗ §6.4,
	§10); значения участников без листов остаются на усмотрение мастера.
	"""
	context = await access.get_session_context(session, session_id, master_id, write=True, master_only=True, require_active=True)

	if order_sort not in ORDER_SORTS:
		raise errors.InvalidGameInput("Неизвестный способ расчёта порядка ходов")

	if roll_initiative and order_sort != "initiative":
		raise errors.InvalidGameInput("Бросок инициативы возможен только при расчётном порядке ходов")

	try:
		prepared = TurnOrderCreate(entries=combatants)
	except ValidationError as error:
		raise errors.InvalidGameInput("Передайте непустую очередь из JSON-объектов допустимого размера") from error

	entries = _validate_entries([deepcopy(item) for item in prepared.entries], order_mode)

	if await _get_tracker(session, session_id, lock=True) is not None:
		raise errors.GameStateConflict("Для этой сессии уже сохранена очередь ходов")

	if roll_initiative:
		entries = await _roll_initiative(session, session_id, context, master_id, entries, initiative_modifier)

	if order_sort == "initiative":
		entries = sort_by_initiative(entries, order_mode)

	tracker = InitiativeTracker(
		session_id=session_id,
		turn_order_json=entries,
		order_mode=order_mode,
		current_index=0,
		round_number=1,
		round_duration_seconds=round_duration_seconds,
		is_active=True,
	)
	session.add(tracker)
	await session.flush()

	# Начало первого хода — такая же граница, как и любая другая: эффекты
	# участника с событием turn_start в end_events снимаются сразу.
	await _tick_turn_effects(session, _first_turn_entries(entries, order_mode), TURN_START_EVENT)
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
	round_changed = False

	if next_round >= DB_INT_MAX:
		raise errors.GameStateConflict("Достигнут предел хранения номера раунда")

	if tracker.order_mode == "simultaneous":
		# Одновременные заявки: все участники действуют в одном окне раунда.
		next_index = 0
		next_round += 1
		round_changed = True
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
			round_changed = True
	elif next_index >= len(order):
		next_index = 0
		next_round += 1
		round_changed = True

	# Границы хода и раунда идут до смены позиции трекера, потому что эффекты
	# требуют сессии без ожидающих изменений. Порядок: закончившийся ход,
	# граница раунда, начавшийся ход.
	end_entries: list[dict] = []
	start_entries: list[dict] = []

	if tracker.order_mode == "grouped":
		end_entries = _group_entries(order, _group_of(order[tracker.current_index]))
		start_entries = _group_entries(order, _group_of(order[next_index]))
	elif tracker.order_mode != "simultaneous":
		end_entries = [order[tracker.current_index]]
		start_entries = [order[next_index]]

	if end_entries:
		await _tick_turn_effects(session, end_entries, TURN_END_EVENT)

	# Тик эффектов раунда идёт только на границе раунда: внутри раунда смена
	# хода длительность в раундах не сокращает.
	if round_changed:
		await _tick_round_effects(session, order, tracker.round_duration_seconds)

	if start_entries:
		await _tick_turn_effects(session, start_entries, TURN_START_EVENT)

	tracker.current_index = next_index
	tracker.round_number = next_round

	await session.flush()
	return tracker

async def set_round_duration(session: AsyncSession, session_id: UUID, master_id: UUID,
		seconds: int) -> InitiativeTracker:
	"""Ручная корректировка длительности раунда (ТЗ §6.4).

	Срок задаёт мастер, а не система по умолчанию: у разных правил раунд
	длится по-разному. Пропуск раунда при этом не восстанавливается.
	"""
	await access.get_session_context(session, session_id, master_id, write=True, master_only=True, require_active=True)
	tracker = await _get_tracker(session, session_id, lock=True)

	if tracker is None:
		raise errors.GameNotFound("Очередь ходов не найдена")

	if isinstance(seconds, bool) or not isinstance(seconds, int) or not 1 <= seconds <= 86400:
		raise errors.InvalidGameInput("Длительность раунда задаётся целым числом от 1 до 86400 секунд")

	tracker.round_duration_seconds = seconds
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