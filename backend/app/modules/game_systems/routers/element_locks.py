# backend/app/modules/game_systems/routers/element_locks.py

"""HTTP-маршруты сессионных блокировок элементов черновика системы (ПР-07).

Блокировка элемента удерживается редактором между транзакциями: у блокировки
есть владелец и срок удержания. Блокировка освобождается владельцем либо
истекает по сроку, после чего элемент может занять другой редактор.

Эти маршруты не проверяют право на редактирование системы: блокировка
удерживает элемент за редактором, но сама по себе не даёт права записи —
право проверяется сервисами черновиков при вызове ``require_editable``.
"""

from __future__ import annotations
from typing import Annotated
from uuid import UUID
from fastapi import APIRouter, Depends, Response
from backend.app.infrastructure.database.session import get_async_session
from backend.app.modules.auth.dependencies import get_current_user
from backend.app.modules.game_systems.errors import GameSystemNotFound, GameSystemRulesConflict
from backend.app.modules.game_systems.schemas.element_lock import (GameSystemElementLockAcquire, GameSystemElementLockRead)
from backend.app.modules.game_systems.services import access_service, element_lock_service
from backend.app.modules.users.models.user import User
from backend.app.web.csrf import enforce_csrf
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession


SessionDependency = Annotated[AsyncSession, Depends(get_async_session)]
CurrentUser = Annotated[User, Depends(get_current_user)]

router = APIRouter(
	prefix="/game-systems/items/{system_id}/locks",
	tags=["game-system-element-locks"],
)


@router.get("/{element}", response_model=GameSystemElementLockRead | None, operation_id="getElementLock")
async def get_element_lock(
	system_id: UUID,
	element: str,
	response: Response,
	session: SessionDependency,
	current_user: CurrentUser,
) -> GameSystemElementLockRead | None:
	"""Прочитать текущее состояние блокировки элемента."""
	response.headers["Cache-Control"] = "no-store"

	try:
		await access_service.require_system_access(
			session,
			system_id,
			current_user,
			access_service.SystemPermission.VIEW,
		)
		lock = await element_lock_service.get_state(session, system_id, element)
		await session.commit()
		return lock

	except GameSystemNotFound as exc:
		await session.rollback()
		from fastapi import HTTPException
		raise HTTPException(status_code=404, detail="Игровая система не найдена") from exc

	except GameSystemRulesConflict as exc:
		await session.rollback()
		from fastapi import HTTPException
		raise HTTPException(status_code=409, detail=str(exc)) from exc

	except Exception:
		await session.rollback()
		raise


@router.post("/{element}", response_model=GameSystemElementLockRead, status_code=201,
	operation_id="acquireElementLock", dependencies=[Depends(enforce_csrf)])
async def acquire_element_lock(
	system_id: UUID,
	element: str,
	data: GameSystemElementLockAcquire,
	response: Response,
	session: SessionDependency,
	current_user: CurrentUser,
) -> GameSystemElementLockRead:
	"""Захватить или продлить блокировку элемента.

	Повторный захват тем же владельцем продлевает срок. Если элемент удерживает
	другой редактор и срок не истёк, захват отклоняется (409).
	"""
	response.headers["Cache-Control"] = "no-store"

	try:
		await access_service.require_system_access(
			session,
			system_id,
			current_user,
			access_service.SystemPermission.EDIT,
		)
		lock = await element_lock_service.acquire(
			session,
			system_id,
			element,
			current_user.id,
			data.hold_seconds,
		)
		await session.commit()
		return lock

	except GameSystemNotFound as exc:
		await session.rollback()
		from fastapi import HTTPException
		raise HTTPException(status_code=404, detail="Игровая система не найдена") from exc

	except GameSystemRulesConflict as exc:
		await session.rollback()
		from fastapi import HTTPException
		raise HTTPException(status_code=409, detail=str(exc)) from exc

	except IntegrityError as exc:
		await session.rollback()
		from fastapi import HTTPException
		raise HTTPException(status_code=409, detail="Состояние блокировки изменилось, повторите операцию") from exc

	except Exception:
		await session.rollback()
		raise


@router.delete("/{element}", status_code=204, operation_id="releaseElementLock",
	dependencies=[Depends(enforce_csrf)])
async def release_element_lock(
	system_id: UUID,
	element: str,
	response: Response,
	session: SessionDependency,
	current_user: CurrentUser,
) -> Response:
	"""Освободить блокировку элемента; только её владельцем.

	Возвращает 204, если блокировка освобождена. Если блокировки нет — тоже 204
	(идемпотентно). Освобождение чужой блокировки отклоняется (409).
	"""
	response.headers["Cache-Control"] = "no-store"

	try:
		await access_service.require_system_access(
			session,
			system_id,
			current_user,
			access_service.SystemPermission.EDIT,
		)
		await element_lock_service.release(session, system_id, element, current_user.id)
		await session.commit()
		return Response(status_code=204, headers={"Cache-Control": "no-store"})

	except GameSystemNotFound as exc:
		await session.rollback()
		from fastapi import HTTPException
		raise HTTPException(status_code=404, detail="Игровая система не найдена") from exc

	except GameSystemRulesConflict as exc:
		await session.rollback()
		from fastapi import HTTPException
		raise HTTPException(status_code=409, detail=str(exc)) from exc

	except Exception:
		await session.rollback()
		raise