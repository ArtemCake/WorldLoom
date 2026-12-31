# backend/app/modules/game_systems/pages.py

"""HTML-страницы каталога, просмотра и конструктора игровых систем."""

from typing import Annotated
from uuid import UUID
from fastapi import APIRouter, Depends, Request
from fastapi_csrf_protect import CsrfProtect
from sqlalchemy.ext.asyncio import AsyncSession
from starlette.responses import HTMLResponse
from backend.app.infrastructure.database.session import get_async_session
from backend.app.modules.auth.dependencies import get_optional_user
from backend.app.modules.game_systems import errors
from backend.app.modules.game_systems.services import access_service
from backend.app.modules.users.models.user import User
from backend.app.web.rendering import render_page


OptionalUser = Annotated[User | None, Depends(get_optional_user)]
PageCsrf = Annotated[CsrfProtect, Depends()]
PageSession = Annotated[AsyncSession, Depends(get_async_session)]

router = APIRouter(prefix="/game-systems/catalog", tags=["game-system-pages"])

async def _can_export(session: AsyncSession, system_id: UUID | None, user: User | None) -> bool:
	"""Есть ли у актора право выгрузить пакет системы.

	Проверка повторяет эндпоинт экспорта: ``active_only=False`` — снятая с
	публикации система выгружается теми же, кому право принадлежит (владелец,
	делегированный редактор, администратор контента).
	"""
	if system_id is None or user is None:
		return False

	try:
		access = await access_service.get_access(session, system_id, user, active_only=False)
	except errors.GameSystemNotFound:
		return False

	return access.allows(access_service.SystemPermission.EXPORT)

async def _render_system_page(request: Request, user: User | None, csrf_protect: CsrfProtect, page_mode: str,
        session: AsyncSession, system_id: UUID | None = None) -> HTMLResponse:
	can_export = await _can_export(session, system_id, user) if page_mode != "list" else False
	context = {
		"user": user,
		"page_mode": page_mode,
		"system_id": str(system_id) if system_id is not None else "",
		"can_export": can_export,
	}

	template = "game_systems/catalog.html" if page_mode == "list" else "game_systems/book.html"
	return render_page(request, template, context, csrf_protect)

@router.get("", response_class=HTMLResponse, name="game_systems_catalog_get")
async def catalog_page(request: Request, user: OptionalUser, csrf_protect: PageCsrf, session: PageSession) -> HTMLResponse:
	return await _render_system_page(request, user, csrf_protect, "list", session)

@router.get("/new", response_class=HTMLResponse, name="game_systems_create_get")
async def create_page(request: Request, user: OptionalUser, csrf_protect: PageCsrf, session: PageSession) -> HTMLResponse:
	return await _render_system_page(request, user, csrf_protect, "create", session)

@router.get("/{system_id}/edit", response_class=HTMLResponse, name="game_systems_edit_get")
async def edit_page(system_id: UUID, request: Request, user: OptionalUser, csrf_protect: PageCsrf,
        session: PageSession) -> HTMLResponse:
	return await _render_system_page(request, user, csrf_protect, "edit", session, system_id)

@router.get("/{system_id}", response_class=HTMLResponse, name="game_systems_view_get")
async def view_page(system_id: UUID, request: Request, user: OptionalUser, csrf_protect: PageCsrf,
        session: PageSession) -> HTMLResponse:
	return await _render_system_page(request, user, csrf_protect, "view", session, system_id)