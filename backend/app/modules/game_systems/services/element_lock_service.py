# backend/app/modules/game_systems/services/element_lock_service.py

"""Сессионные блокировки элементов черновика системы (ПР-07, ТЗ §4.1, ОЭ-12).

Редактор, открывший элемент на правку, удерживает его блокировку между
транзакциями: у блокировки есть владелец и срок удержания. Блокировка
освобождается владельцем либо истекает по сроку, после чего элемент может
занять другой редактор. Это отдельный слой поверх транзакционной блокировки
строки черновика: она сериализует саму запись, а блокировка элемента
удерживает его за редактором, пока тот работает.

Сервис не выполняет commit и rollback: транзакцией управляет вызывающий слой.
"""

from __future__ import annotations
from datetime import datetime, timedelta, timezone
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from backend.app.modules.game_systems import errors
from backend.app.modules.game_systems.models.element_lock import GameSystemElementLock
from backend.app.modules.game_systems.schemas.element_lock import GameSystemElementLockRead

#: Блокируемые элементы черновика системы.
ELEMENT_MECHANIC = "mechanic"
ELEMENT_TEXT = "text"
ELEMENTS: tuple[str, ...] = (ELEMENT_MECHANIC, ELEMENT_TEXT)

#: Срок удержания блокировки по умолчанию, минимум и максимум в секундах.
DEFAULT_HOLD_SECONDS = 300
MIN_HOLD_SECONDS = 30
MAX_HOLD_SECONDS = 3600


def _require_element(element: str) -> str:
	"""Принять только механику или текст."""
	if element not in ELEMENTS:
		raise errors.GameSystemRulesConflict(
			"Блокировать можно только элемент механики или текста"
		)
	return element


def _require_hold_seconds(hold_seconds: int | None) -> int:
	"""Принять срок удержания в допустимых пределах."""
	if hold_seconds is None:
		return DEFAULT_HOLD_SECONDS
	if hold_seconds < MIN_HOLD_SECONDS or hold_seconds > MAX_HOLD_SECONDS:
		raise errors.GameSystemRulesConflict(
			"Срок удержания блокировки должен быть от "
			f"{MIN_HOLD_SECONDS} до {MAX_HOLD_SECONDS} секунд"
		)
	return hold_seconds


def _read(lock: GameSystemElementLock) -> GameSystemElementLockRead:
	return GameSystemElementLockRead(
		system_id=lock.system_id,
		element=lock.element,
		owner_id=lock.owner_id,
		acquired_at=lock.acquired_at,
		expires_at=lock.expires_at,
	)


async def _find_lock(
	session: AsyncSession,
	system_id: UUID,
	element: str,
	*,
	write: bool,
) -> GameSystemElementLock | None:
	statement = (
		select(GameSystemElementLock)
		.where(
			GameSystemElementLock.system_id == system_id,
			GameSystemElementLock.element == element,
		)
		.limit(1)
	)
	if write:
		statement = statement.with_for_update()
	return (await session.execute(statement)).scalar_one_or_none()


def _is_live(lock: GameSystemElementLock | None, now: datetime) -> bool:
	return lock is not None and lock.expires_at > now


async def acquire(
	session: AsyncSession,
	system_id: UUID,
	element: str,
	owner_id: UUID,
	hold_seconds: int | None = None,
) -> GameSystemElementLockRead:
	"""Захватить или продлить блокировку элемента владельцем.

	Повторный захват тем же владельцем продлевает срок. Если элемент удерживает
	другой редактор и срок не истёк, захват отклоняется.
	"""
	element = _require_element(element)
	hold = _require_hold_seconds(hold_seconds)
	now = datetime.now(timezone.utc)

	lock = await _find_lock(session, system_id, element, write=True)

	if _is_live(lock, now):
		if lock.owner_id != owner_id:
			raise errors.GameSystemRulesConflict(
				"Элемент удерживается другим редактором"
			)
		lock.acquired_at = now
		lock.expires_at = now + timedelta(seconds=hold)
		await session.flush()
		return _read(lock)

	if lock is None:
		lock = GameSystemElementLock(
			system_id=system_id,
			element=element,
			owner_id=owner_id,
			acquired_at=now,
			expires_at=now + timedelta(seconds=hold),
		)
		session.add(lock)
	else:
		# Срок истёк: элемент свободен, занимаем его новым владельцем.
		lock.owner_id = owner_id
		lock.acquired_at = now
		lock.expires_at = now + timedelta(seconds=hold)

	await session.flush()
	return _read(lock)


async def release(
	session: AsyncSession,
	system_id: UUID,
	element: str,
	owner_id: UUID,
) -> bool:
	"""Освободить блокировку элемента; только её владельцем.

	Возвращает ``False``, если блокировки нет. Освобождение чужой блокировки
	отклоняется.
	"""
	element = _require_element(element)
	lock = await _find_lock(session, system_id, element, write=True)

	if lock is None:
		return False
	if lock.owner_id != owner_id:
		raise errors.GameSystemRulesConflict(
			"Блокировку может освободить только её владелец"
		)

	await session.delete(lock)
	await session.flush()
	return True


async def get_state(
	session: AsyncSession,
	system_id: UUID,
	element: str,
) -> GameSystemElementLockRead | None:
	"""Текущая блокировка элемента; истёкшая считается отсутствующей."""
	element = _require_element(element)
	now = datetime.now(timezone.utc)
	lock = await _find_lock(session, system_id, element, write=False)

	if not _is_live(lock, now):
		return None
	return _read(lock)


async def require_editable(
	session: AsyncSession,
	system_id: UUID,
	element: str,
	actor_id: UUID | None,
) -> None:
	"""Разрешить правку, если элемент не удерживается другим редактором.

	Вызывается сервисами записи черновика: чужая живая блокировка элемента
	запрещает запись, своя или отсутствующая — разрешает. Автор без
	идентификатора не может обойти чужую блокировку.
	"""
	element = _require_element(element)
	now = datetime.now(timezone.utc)
	lock = await _find_lock(session, system_id, element, write=False)

	if _is_live(lock, now) and lock.owner_id != actor_id:
		raise errors.GameSystemRulesConflict(
			"Элемент заблокирован другим редактором"
		)