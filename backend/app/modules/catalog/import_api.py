# backend/app/modules/catalog/import_api.py

"""HTTP API импорта справочных данных с внешних источников (dnd.su).

Импорт доступен пользователю с правом редактирования игровой системы
(``SystemPermission.EDIT``). Создаваемые записи помечаются публичной
видимостью и принадлежат импортировавшему пользователю.
"""

from __future__ import annotations

from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Response
from pydantic import BaseModel, Field, HttpUrl
from sqlalchemy.ext.asyncio import AsyncSession

from backend.app.infrastructure.database.session import get_async_session
from backend.app.modules.auth.dependencies import get_current_user
from backend.app.modules.catalog.http import catalog_operation
from backend.app.modules.catalog.import_service import import_spells_from_dnd_su
from backend.app.modules.game_systems.services.access_service import (
	SystemPermission,
	require_system_access,
)
from backend.app.modules.users.models.user import User
from backend.app.web.csrf import enforce_csrf


SessionDependency = Annotated[AsyncSession, Depends(get_async_session)]
CurrentUser = Annotated[User, Depends(get_current_user)]

router = APIRouter(prefix="/game-systems", tags=["import"])


class DndSuImportRequest(BaseModel):
	"""Запрос импорта заклинаний с dnd.su."""

	spell_urls: list[HttpUrl] = Field(
		min_length=1,
		max_length=200,
		description="Полные URL карточек заклинаний dnd.su.",
	)


class DndSuImportSpellRead(BaseModel):
	"""Импортированное заклинание."""

	id: UUID
	name: str
	slug: str
	level: int


class DndSuImportResponse(BaseModel):
	"""Результат импорта."""

	imported: list[DndSuImportSpellRead]
	skipped: list[str]
	failed: list[dict[str, str]]


@router.post(
	"/{system_id}/import/dnd-su",
	response_model=DndSuImportResponse,
	operation_id="importDndSuSpells",
	dependencies=[Depends(enforce_csrf)],
)
async def import_dnd_su_spells(
	system_id: UUID,
	data: DndSuImportRequest,
	response: Response,
	session: SessionDependency,
	current_user: CurrentUser,
) -> DndSuImportResponse:
	"""Импортировать заклинания с dnd.su в игровую систему."""
	response.headers["Cache-Control"] = "no-store"

	async with catalog_operation(session, write=True):
		await require_system_access(session, system_id, current_user, SystemPermission.EDIT)

		urls = [str(url) for url in data.spell_urls]
		report = await import_spells_from_dnd_su(session, system_id, current_user.id, urls)

	return DndSuImportResponse(
		imported=[
			DndSuImportSpellRead(id=spell.id, name=spell.name, slug=spell.slug, level=spell.level)
			for spell in report.imported
		],
		skipped=report.skipped,
		failed=[{"url": url, "error": error} for url, error in report.failed],
	)