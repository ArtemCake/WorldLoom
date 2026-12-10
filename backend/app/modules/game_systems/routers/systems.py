# backend/app/modules/game_systems/routers/systems.py

"""Чтение опубликованных правил игровых систем и управление их правами."""

from __future__ import annotations
import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Annotated
from uuid import UUID
from fastapi import (APIRouter, Depends, HTTPException, Response)
from fastapi.responses import JSONResponse
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession
from backend.app.infrastructure.database.session import (get_async_session)
from backend.app.modules.auth.dependencies import (get_current_user)
from backend.app.modules.game_systems.errors import (GameSystemError, GameSystemAccessDenied, GameSystemAccessGrantError, GameSystemNotFound, GameSystemRulesConflict, GameSystemRulesStorageError)
from backend.app.modules.game_systems.schemas.game_rules import (GameSystemRulesPublishedState, GameSystemRulesVersionRead)
from backend.app.modules.game_systems.schemas.game_system_access import (GameSystemAccessGrantRead, GameSystemAccessGrantWrite, GameSystemAccessRead, GameSystemVisibilityWrite)
from backend.app.modules.game_systems.schemas.game_system_copy import GameSystemCopyRead, GameSystemCopyWrite
from backend.app.modules.game_systems.services import (access_service, copy_service, editor_service, grant_service)
from backend.app.modules.users.models.user import User
from backend.app.modules.game_systems.schemas.game_rules import GameSystemRulesVersionPage
from backend.app.modules.game_systems.schemas.game_system_versions import (
	GameSystemTextPublishedState, GameSystemTextVersionPage, GameSystemTextVersionRead,
	GameSystemMechanicPublishedState, GameSystemMechanicVersionPage, GameSystemMechanicVersionRead,
	GameSystemVersionPage, GameSystemCurrentVersionState, GameSystemVersionRead,
	GameSystemPublishedDocumentState,
)
from backend.app.modules.game_systems.services import text_service, mechanic_service, version_service
from backend.app.web.csrf import enforce_csrf


logger = logging.getLogger(__name__)

SessionDependency = Annotated[
	AsyncSession,
	Depends(get_async_session),
]

CurrentUser = Annotated[
	User,
	Depends(get_current_user),
]

async def require_system_view_access(system_id: UUID, session: SessionDependency, current_user: CurrentUser) -> None:
	"""Проверить видимость системы и право на её чтение.

	Закрытая для актора система отвечает 404, чтобы отказ не раскрывал её
	существование; запрет явной операции отвечает 403.
	"""
	try:
		await access_service.require_system_access(
			session,
			system_id,
			current_user,
			access_service.SystemPermission.VIEW,
		)

	except GameSystemAccessDenied as exc:
		raise HTTPException(
			status_code=403,
			detail="Недостаточно прав для операции с игровой системой",
		) from exc

	except GameSystemNotFound as exc:
		raise HTTPException(
			status_code=404,
			detail="Система или публикация не найдена",
		) from exc

router = APIRouter(
	prefix="/game-systems",
	tags=["game-systems"],
	dependencies=[Depends(get_current_user), Depends(require_system_view_access)],
)

@asynccontextmanager
async def _read_operation(session: AsyncSession) -> AsyncIterator[None]:
	"""Освободить транзакцию чтения до возврата схемы ответа."""
	try:
		yield

	except GameSystemNotFound as exc:
		raise HTTPException(
			status_code=404,
			detail="Система или публикация не найдена",
		) from exc

	except GameSystemAccessDenied as exc:
		raise HTTPException(
			status_code=403,
			detail="Недостаточно прав для операции с игровой системой",
		) from exc

	except GameSystemRulesStorageError as exc:
		logger.exception(
			"Неподдерживаемые сохранённые правила"
		)
		raise HTTPException(
			status_code=500,
			detail="Не удалось прочитать сохранённые правила",
		) from exc

	except GameSystemError as exc:
		logger.exception(
			"Ошибка чтения правил игровой системы"
		)
		raise HTTPException(
			status_code=500,
			detail="Не удалось получить правила",
		) from exc

	finally:
		await session.rollback()

@router.get("/items/{system_id}/rules/latest", response_model=GameSystemRulesPublishedState, operation_id="getActiveGameSystemPublishedRules")
async def get_latest_rules(system_id: UUID, response: Response, session: SessionDependency) -> GameSystemRulesPublishedState:
	response.headers["Cache-Control"] = "no-store"

	async with _read_operation(session):
		version = await editor_service.get_latest_rules_version(
			session,
			system_id,
		)
		return GameSystemRulesPublishedState(version=version)

@router.get("/items/{system_id}/rules/versions", response_model=GameSystemRulesVersionPage)
async def get_rules_history(system_id: UUID, response: Response, session: SessionDependency, limit: int = 20, before: int | None = None):
	response.headers["Cache-Control"] = "no-store"

	async with _read_operation(session):
		return await editor_service.list_publications(session, system_id, limit=limit, before=before)

@router.get("/items/{system_id}/rules/versions/{version_id}", response_model=GameSystemRulesVersionRead, operation_id="getActiveGameSystemRulesVersion")
async def get_rules_version(system_id: UUID, version_id: UUID, response: Response, session: SessionDependency) -> GameSystemRulesVersionRead:
	response.headers["Cache-Control"] = "no-store"

	async with _read_operation(session):
		return await editor_service.get_rules_version(
			session,
			system_id,
			version_id,
		)


# ── Публичные read-маршруты для раздельных блоков ─────────────────────────────

@router.get("/items/{system_id}/text/latest", response_model=GameSystemTextPublishedState, operation_id="getActiveGameSystemLatestText")
async def get_latest_text(system_id: UUID, response: Response, session: SessionDependency) -> GameSystemTextPublishedState:
	response.headers["Cache-Control"] = "no-store"

	async with _read_operation(session):
		version = await text_service.get_latest_text_version(session, system_id)
		return GameSystemTextPublishedState(version=version)


@router.get("/items/{system_id}/text/versions", response_model=GameSystemTextVersionPage, operation_id="listActiveGameSystemTextVersions")
async def list_text_versions(system_id: UUID, response: Response, session: SessionDependency, limit: int = 20, before: int | None = None) -> GameSystemTextVersionPage:
	response.headers["Cache-Control"] = "no-store"

	async with _read_operation(session):
		return await text_service.list_text_versions(session, system_id, limit=limit, before=before)


@router.get("/items/{system_id}/text/versions/{version_id}", response_model=GameSystemTextVersionRead, operation_id="getActiveGameSystemTextVersion")
async def get_text_version(system_id: UUID, version_id: UUID, response: Response, session: SessionDependency) -> GameSystemTextVersionRead:
	response.headers["Cache-Control"] = "no-store"

	async with _read_operation(session):
		return await text_service.get_text_version(session, system_id, version_id)


@router.get("/items/{system_id}/mechanic/latest", response_model=GameSystemMechanicPublishedState, operation_id="getActiveGameSystemLatestMechanic")
async def get_latest_mechanic(system_id: UUID, response: Response, session: SessionDependency) -> GameSystemMechanicPublishedState:
	response.headers["Cache-Control"] = "no-store"

	async with _read_operation(session):
		version = await mechanic_service.get_latest_mechanic_version(session, system_id)
		return GameSystemMechanicPublishedState(version=version)


@router.get("/items/{system_id}/mechanic/versions", response_model=GameSystemMechanicVersionPage, operation_id="listActiveGameSystemMechanicVersions")
async def list_mechanic_versions(system_id: UUID, response: Response, session: SessionDependency, limit: int = 20, before: int | None = None) -> GameSystemMechanicVersionPage:
	response.headers["Cache-Control"] = "no-store"

	async with _read_operation(session):
		return await mechanic_service.list_mechanic_versions(session, system_id, limit=limit, before=before)


@router.get("/items/{system_id}/mechanic/versions/{version_id}", response_model=GameSystemMechanicVersionRead, operation_id="getActiveGameSystemMechanicVersion")
async def get_mechanic_version(system_id: UUID, version_id: UUID, response: Response, session: SessionDependency) -> GameSystemMechanicVersionRead:
	response.headers["Cache-Control"] = "no-store"

	async with _read_operation(session):
		return await mechanic_service.get_mechanic_version(session, system_id, version_id)


@router.get("/items/{system_id}/versions/current", response_model=GameSystemCurrentVersionState, operation_id="getCurrentGameSystemVersion")
async def get_current_version(system_id: UUID, response: Response, session: SessionDependency) -> GameSystemCurrentVersionState:
	response.headers["Cache-Control"] = "no-store"

	async with _read_operation(session):
		return await version_service.get_current_version_state(session, system_id)


@router.get("/items/{system_id}/versions", response_model=GameSystemVersionPage, operation_id="listActiveGameSystemVersions")
async def list_system_versions(system_id: UUID, response: Response, session: SessionDependency, limit: int = 20, before: int | None = None) -> GameSystemVersionPage:
	response.headers["Cache-Control"] = "no-store"

	async with _read_operation(session):
		return await version_service.list_system_versions(session, system_id, limit=limit, before=before)


@router.get("/items/{system_id}/versions/{version_id}", response_model=GameSystemVersionRead, operation_id="getActiveGameSystemVersion")
async def get_system_version(system_id: UUID, version_id: UUID, response: Response, session: SessionDependency) -> GameSystemVersionRead:
	response.headers["Cache-Control"] = "no-store"

	async with _read_operation(session):
		return await version_service.get_system_version(session, system_id, version_id)


@router.get("/items/{system_id}/published", response_model=GameSystemPublishedDocumentState, operation_id="getActiveGameSystemPublishedDocument")
async def get_published_document(system_id: UUID, response: Response, session: SessionDependency) -> GameSystemPublishedDocumentState:
	response.headers["Cache-Control"] = "no-store"

	async with _read_operation(session):
		return await version_service.get_published_document(session, system_id)


@router.get("/items/{system_id}/published/{version_id}", response_model=GameSystemPublishedDocumentState, operation_id="getActiveGameSystemPublishedVersionDocument")
async def get_published_version_document(system_id: UUID, version_id: UUID, response: Response, session: SessionDependency) -> GameSystemPublishedDocumentState:
	response.headers["Cache-Control"] = "no-store"

	async with _read_operation(session):
		return await version_service.get_published_document(session, system_id, version_id)


# ── Права на систему: владелец разработки и делегированные роли ───────────────

@asynccontextmanager
async def _access_operation(session: AsyncSession) -> AsyncIterator[None]:
	"""Закрыть транзакцию изменения прав одним порядком.

	Откат обязателен на любой ошибке: иначе частичная выдача роли остаётся
	в сессии и может быть записана следующим запросом.
	"""
	try:
		yield

	except GameSystemAccessDenied as exc:
		await session.rollback()
		raise HTTPException(
			status_code=403,
			detail="Недостаточно прав для операции с игровой системой",
		) from exc

	except GameSystemNotFound as exc:
		await session.rollback()
		raise HTTPException(
			status_code=404,
			detail="Система или публикация не найдена",
		) from exc

	except GameSystemAccessGrantError as exc:
		await session.rollback()
		raise HTTPException(
			status_code=422,
			detail=str(exc),
		) from exc

	except IntegrityError as exc:
		await session.rollback()
		raise HTTPException(
			status_code=409,
			detail="Роль уже выдана или состояние системы изменилось",
		) from exc

	except GameSystemError as exc:
		logger.exception("Ошибка управления правами игровой системы")
		await session.rollback()
		raise HTTPException(
			status_code=500,
			detail="Не удалось изменить права",
		) from exc

	else:
		await session.commit()


@router.get("/items/{system_id}/access", response_model=GameSystemAccessRead, operation_id="getGameSystemAccess")
async def get_system_access(system_id: UUID, response: Response, session: SessionDependency, current_user: CurrentUser) -> GameSystemAccessRead:
	"""Показать владельца, область видимости и делегированные роли."""
	response.headers["Cache-Control"] = "no-store"

	async with _read_operation(session):
		return await grant_service.list_access(session, system_id, current_user)


@router.put("/items/{system_id}/access/users/{user_id}", response_model=GameSystemAccessGrantRead, operation_id="setGameSystemAccessRole",
            dependencies=[Depends(enforce_csrf)])
async def set_system_access_role(system_id: UUID, user_id: UUID, data: GameSystemAccessGrantWrite, response: Response, session: SessionDependency,
        current_user: CurrentUser) -> GameSystemAccessGrantRead:
	"""Выдать или заменить делегированную роль пользователя."""
	response.headers["Cache-Control"] = "no-store"

	async with _access_operation(session):
		return await grant_service.set_role(session, system_id, user_id, data.role, current_user)


@router.delete("/items/{system_id}/access/users/{user_id}", status_code=204, operation_id="revokeGameSystemAccessRole",
               dependencies=[Depends(enforce_csrf)])
async def revoke_system_access_role(system_id: UUID, user_id: UUID, response: Response, session: SessionDependency, current_user: CurrentUser) -> Response:
	"""Снять делегированную роль пользователя."""
	response.headers["Cache-Control"] = "no-store"

	async with _access_operation(session):
		await grant_service.revoke_role(session, system_id, user_id, current_user)

	return Response(status_code=204, headers={"Cache-Control": "no-store"})


@router.put("/items/{system_id}/access/visibility", response_model=GameSystemAccessRead, operation_id="setGameSystemVisibility",
            dependencies=[Depends(enforce_csrf)])
async def set_system_visibility(system_id: UUID, data: GameSystemVisibilityWrite, response: Response, session: SessionDependency,
        current_user: CurrentUser) -> GameSystemAccessRead:
	"""Изменить область видимости карточки системы."""
	response.headers["Cache-Control"] = "no-store"

	async with _access_operation(session):
		return await grant_service.set_visibility(session, system_id, data.visibility_scope, current_user)


# ── Копия и производная системы (ТЗ §14.1) ────────────────────────────────────

@asynccontextmanager
async def _reproduce_operation(session: AsyncSession) -> AsyncIterator[None]:
	"""Закрыть транзакцию создания копии или производной одним порядком.

	Занятые название и код — это нормальный конфликт (409), а не сбой:
	уникальности карточки глобальны и проверяются до вставки.
	"""
	try:
		yield

	except GameSystemAccessDenied as exc:
		await session.rollback()
		raise HTTPException(
			status_code=403,
			detail="Недостаточно прав для операции с игровой системой",
		) from exc

	except GameSystemNotFound as exc:
		await session.rollback()
		raise HTTPException(
			status_code=404,
			detail="Система или публикация не найдена",
		) from exc

	except GameSystemRulesConflict as exc:
		await session.rollback()
		raise HTTPException(
			status_code=409,
			detail=str(exc),
		) from exc

	except IntegrityError as exc:
		await session.rollback()
		raise HTTPException(
			status_code=409,
			detail="Состояние системы изменилось, повторите операцию",
		) from exc

	except GameSystemError as exc:
		logger.exception("Ошибка копирования игровой системы")
		await session.rollback()
		raise HTTPException(
			status_code=500,
			detail="Не удалось создать копию системы",
		) from exc

	else:
		await session.commit()


@router.post("/items/{system_id}/copy", response_model=GameSystemCopyRead, status_code=201,
            operation_id="copyGameSystem", dependencies=[Depends(enforce_csrf)])
async def copy_game_system(system_id: UUID, data: GameSystemCopyWrite, response: Response, session: SessionDependency,
        current_user: CurrentUser) -> GameSystemCopyRead:
	"""Создать независимую копию системы (право ``copy``)."""
	response.headers["Cache-Control"] = "no-store"

	async with _reproduce_operation(session):
		return await copy_service.copy_system(session, system_id, current_user, name=data.name, slug=data.slug)

@router.get("/items/{system_id}/export", operation_id="exportGameSystem")
async def export_game_system(system_id: UUID, session: SessionDependency,
        current_user: CurrentUser) -> JSONResponse:
	"""Экспортировать игровую систему в структурированный пакет (право ``export``).

	Пакет содержит карточку системы, последние публикации, текущий комплект
	и собранный документ. Формат: ``worldloom.game_system`` v1.
	Пакет не раскрывает закрытое: экспорт доступен только владельцу,
	редактору и администратору контента.
	"""
	from backend.app.modules.game_systems.services import export_service

	async with _read_operation(session):
		package = await export_service.export_system(session, system_id, current_user)

	filename = f"{package['system']['slug'] or 'game-system'}-export.json"
	return JSONResponse(
		package,
		headers={
			"Content-Disposition": f'attachment; filename="{filename}"',
			"Cache-Control": "no-store",
		},
	)


@router.post("/items/{system_id}/derive", response_model=GameSystemCopyRead, status_code=201,
            operation_id="deriveGameSystem", dependencies=[Depends(enforce_csrf)])
async def derive_game_system(system_id: UUID, data: GameSystemCopyWrite, response: Response, session: SessionDependency,
        current_user: CurrentUser) -> GameSystemCopyRead:
	"""Создать производную с сохранённой связью (право ``derive``)."""
	response.headers["Cache-Control"] = "no-store"

	async with _reproduce_operation(session):
		return await copy_service.derive_system(session, system_id, current_user, name=data.name, slug=data.slug)