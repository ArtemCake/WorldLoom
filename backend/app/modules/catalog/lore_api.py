# backend/app/modules/catalog/lore_api.py

"""HTTP API статей лора игровой системы.

Видимость: публичные + собственные; запись требует входа и CSRF.
"""

from __future__ import annotations

from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Query, Response
from sqlalchemy.ext.asyncio import AsyncSession

from backend.app.infrastructure.database.session import get_async_session
from backend.app.modules.auth.dependencies import get_current_user
from backend.app.modules.catalog.http import catalog_operation
from backend.app.modules.catalog.lore_schemas import LoreEntryCreate, LoreEntryRead, LoreEntryUpdate
from backend.app.modules.catalog.lore_service import (
	create_lore_entry,
	delete_lore_entry,
	get_lore_entry,
	list_lore_entries,
	update_lore_entry,
)
from backend.app.modules.catalog.npc_api import get_system_or_404
from backend.app.modules.users.models.user import User
from backend.app.web.csrf import enforce_csrf


SessionDependency = Annotated[AsyncSession, Depends(get_async_session)]
CurrentUser = Annotated[User, Depends(get_current_user)]


router = APIRouter(prefix="/game-systems", tags=["lore"])


@router.get("/{system_id}/lore", response_model=list[LoreEntryRead], operation_id="listLoreEntries")
async def list_lore_endpoint(
	system_id: UUID,
	response: Response,
	session: SessionDependency,
	current_user: CurrentUser,
	entry_type: str | None = Query(default=None, max_length=50),
	parent_entry_id: UUID | None = Query(default=None),
	limit: int = Query(default=50, ge=1, le=200),
	offset: int = Query(default=0, ge=0),
) -> list[LoreEntryRead]:
	response.headers["Cache-Control"] = "no-store"
	async with catalog_operation(session):
		await get_system_or_404(session, system_id)
		entries = await list_lore_entries(
			session,
			system_id,
			current_user.id,
			entry_type=entry_type,
			parent_entry_id=parent_entry_id,
			limit=limit,
			offset=offset,
		)
		return [LoreEntryRead.model_validate(entry) for entry in entries]


@router.get("/{system_id}/lore/{entry_id}", response_model=LoreEntryRead, operation_id="getLoreEntry")
async def get_lore_endpoint(
	system_id: UUID,
	entry_id: UUID,
	response: Response,
	session: SessionDependency,
	current_user: CurrentUser,
) -> LoreEntryRead:
	response.headers["Cache-Control"] = "no-store"
	async with catalog_operation(session):
		await get_system_or_404(session, system_id)
		entry = await get_lore_entry(session, entry_id, system_id, current_user.id)
		return LoreEntryRead.model_validate(entry)


@router.post("/{system_id}/lore", response_model=LoreEntryRead, status_code=201,
	operation_id="createLoreEntry", dependencies=[Depends(enforce_csrf)])
async def create_lore_endpoint(
	system_id: UUID,
	data: LoreEntryCreate,
	response: Response,
	session: SessionDependency,
	current_user: CurrentUser,
) -> LoreEntryRead:
	response.headers["Cache-Control"] = "no-store"
	async with catalog_operation(session, write=True):
		await get_system_or_404(session, system_id)
		entry = await create_lore_entry(session, system_id, current_user.id, data)
		return LoreEntryRead.model_validate(entry)


@router.patch("/{system_id}/lore/{entry_id}", response_model=LoreEntryRead,
	operation_id="updateLoreEntry", dependencies=[Depends(enforce_csrf)])
async def update_lore_endpoint(
	system_id: UUID,
	entry_id: UUID,
	data: LoreEntryUpdate,
	response: Response,
	session: SessionDependency,
	current_user: CurrentUser,
) -> LoreEntryRead:
	response.headers["Cache-Control"] = "no-store"
	async with catalog_operation(session, write=True):
		await get_system_or_404(session, system_id)
		entry = await update_lore_entry(session, entry_id, system_id, current_user.id, data)
		return LoreEntryRead.model_validate(entry)


@router.delete("/{system_id}/lore/{entry_id}", status_code=204,
	operation_id="deleteLoreEntry", dependencies=[Depends(enforce_csrf)])
async def delete_lore_endpoint(
	system_id: UUID,
	entry_id: UUID,
	response: Response,
	session: SessionDependency,
	current_user: CurrentUser,
) -> Response:
	response.headers["Cache-Control"] = "no-store"
	async with catalog_operation(session, write=True):
		await get_system_or_404(session, system_id)
		await delete_lore_entry(session, entry_id, system_id, current_user.id)
	return Response(status_code=204, headers={"Cache-Control": "no-store"})
