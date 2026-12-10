# backend/app/modules/catalog/npc_api.py

"""HTTP API каталога NPC и тегов.

Создаёт, читает, обновляет и удаляет NPC в рамках игровой системы.
Видимые данные — только публичные (visibility_scope = "public") + собственные.
Мастер игры видит все NPC своей системы.
"""

from __future__ import annotations

from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Query, Response
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import lazyload

from backend.app.infrastructure.database.session import get_async_session
from backend.app.modules.auth.dependencies import get_current_user
from backend.app.modules.catalog.errors import CatalogNotFound
from backend.app.modules.catalog.http import catalog_operation
from backend.app.modules.catalog.npc_schemas import (
    NPCCreate,
    NPCRead,
    NPCUpdate,
)
from backend.app.modules.catalog.npc_type_schemas import (
    NPCTagCreate,
    NPCTagRead,
    NPCTagUpdate,
)
from backend.app.modules.catalog.npc_service import (
    build_npc_read,
    list_npcs_for_system,
    get_npc,
    create_npc,
    update_npc,
    delete_npc,
    list_npc_tags_for_system,
    get_npc_tag,
    create_npc_tag,
    update_npc_tag,
    delete_npc_tag,
)
from backend.app.modules.game_systems.models.game_systems import GameSystem
from backend.app.modules.users.models.user import User
from backend.app.web.csrf import enforce_csrf


SessionDependency = Annotated[AsyncSession, Depends(get_async_session)]
CurrentUser = Annotated[User, Depends(get_current_user)]


router = APIRouter(prefix="/game-systems", tags=["npc-catalog"])
# --------------------------------------------------------------------------- #
#  NPC
# --------------------------------------------------------------------------- #

@router.get("/{system_id}/npcs", response_model=list[NPCRead], operation_id="listNpcs")
async def list_npcs(
	system_id: UUID,
	response: Response,
	session: SessionDependency,
	current_user: CurrentUser,
	limit: int = Query(default=50, ge=1, le=200),
	offset: int = Query(default=0, ge=0),
) -> list[NPCRead]:
	response.headers["Cache-Control"] = "no-store"
	async with catalog_operation(session):
		await get_system_or_404(session, system_id)
		npcs = await list_npcs_for_system(session, system_id, current_user.id, limit=limit, offset=offset)
		return [build_npc_read(npc, current_user.id) for npc in npcs]


@router.get("/{system_id}/npcs/{npc_id}", response_model=NPCRead, operation_id="getNpc")
async def get_npc_endpoint(
	system_id: UUID,
	npc_id: UUID,
	response: Response,
	session: SessionDependency,
	current_user: CurrentUser,
) -> NPCRead:
	response.headers["Cache-Control"] = "no-store"
	async with catalog_operation(session):
		await get_system_or_404(session, system_id)
		npc = await get_npc(session, npc_id, system_id, current_user.id)
		return build_npc_read(npc, current_user.id)


@router.post("/{system_id}/npcs", response_model=NPCRead, status_code=201,
	operation_id="createNpc", dependencies=[Depends(enforce_csrf)])
async def create_npc_endpoint(
	system_id: UUID,
	data: NPCCreate,
	response: Response,
	session: SessionDependency,
	current_user: CurrentUser,
) -> NPCRead:
	response.headers["Cache-Control"] = "no-store"
	async with catalog_operation(session, write=True):
		await get_system_or_404(session, system_id)
		npc = await create_npc(session, system_id, current_user.id, data)
		return build_npc_read(npc, current_user.id)


@router.patch("/{system_id}/npcs/{npc_id}", response_model=NPCRead,
	operation_id="updateNpc", dependencies=[Depends(enforce_csrf)])
async def update_npc_endpoint(
	system_id: UUID,
	npc_id: UUID,
	data: NPCUpdate,
	response: Response,
	session: SessionDependency,
	current_user: CurrentUser,
) -> NPCRead:
	response.headers["Cache-Control"] = "no-store"
	async with catalog_operation(session, write=True):
		await get_system_or_404(session, system_id)
		npc = await update_npc(session, npc_id, system_id, current_user.id, data)
		return build_npc_read(npc, current_user.id)


@router.delete("/{system_id}/npcs/{npc_id}", status_code=204,
	operation_id="deleteNpc", dependencies=[Depends(enforce_csrf)])
async def delete_npc_endpoint(
	system_id: UUID,
	npc_id: UUID,
	response: Response,
	session: SessionDependency,
	current_user: CurrentUser,
) -> Response:
	response.headers["Cache-Control"] = "no-store"
	async with catalog_operation(session, write=True):
		await get_system_or_404(session, system_id)
		await delete_npc(session, npc_id, system_id, current_user.id)
	return Response(status_code=204, headers={"Cache-Control": "no-store"})


# --------------------------------------------------------------------------- #
#  NPC Tags
# --------------------------------------------------------------------------- #

@router.get("/{system_id}/npc-tags", response_model=list[NPCTagRead], operation_id="listNpcTags")
async def list_npc_tags(
	system_id: UUID,
	response: Response,
	session: SessionDependency,
	current_user: CurrentUser,
) -> list[NPCTagRead]:
	response.headers["Cache-Control"] = "no-store"
	async with catalog_operation(session):
		await get_system_or_404(session, system_id)
		tags = await list_npc_tags_for_system(session, system_id, current_user.id)
		return [NPCTagRead.model_validate(tag) for tag in tags]


@router.get("/{system_id}/npc-tags/{tag_id}", response_model=NPCTagRead, operation_id="getNpcTag")
async def get_npc_tag_endpoint(
	system_id: UUID,
	tag_id: UUID,
	response: Response,
	session: SessionDependency,
	current_user: CurrentUser,
) -> NPCTagRead:
	response.headers["Cache-Control"] = "no-store"
	async with catalog_operation(session):
		await get_system_or_404(session, system_id)
		tag = await get_npc_tag(session, tag_id, system_id, current_user.id)
		return NPCTagRead.model_validate(tag)


@router.post("/{system_id}/npc-tags", response_model=NPCTagRead, status_code=201,
	operation_id="createNpcTag", dependencies=[Depends(enforce_csrf)])
async def create_npc_tag_endpoint(
	system_id: UUID,
	data: NPCTagCreate,
	response: Response,
	session: SessionDependency,
	current_user: CurrentUser,
) -> NPCTagRead:
	response.headers["Cache-Control"] = "no-store"
	async with catalog_operation(session, write=True):
		await get_system_or_404(session, system_id)
		tag = await create_npc_tag(session, system_id, current_user.id, data)
		return NPCTagRead.model_validate(tag)


@router.patch("/{system_id}/npc-tags/{tag_id}", response_model=NPCTagRead,
	operation_id="updateNpcTag", dependencies=[Depends(enforce_csrf)])
async def update_npc_tag_endpoint(
	system_id: UUID,
	tag_id: UUID,
	data: NPCTagUpdate,
	response: Response,
	session: SessionDependency,
	current_user: CurrentUser,
) -> NPCTagRead:
	response.headers["Cache-Control"] = "no-store"
	async with catalog_operation(session, write=True):
		await get_system_or_404(session, system_id)
		tag = await update_npc_tag(session, tag_id, system_id, current_user.id, data)
		return NPCTagRead.model_validate(tag)


@router.delete("/{system_id}/npc-tags/{tag_id}", status_code=204,
	operation_id="deleteNpcTag", dependencies=[Depends(enforce_csrf)])
async def delete_npc_tag_endpoint(
	system_id: UUID,
	tag_id: UUID,
	response: Response,
	session: SessionDependency,
	current_user: CurrentUser,
) -> Response:
	response.headers["Cache-Control"] = "no-store"
	async with catalog_operation(session, write=True):
		await get_system_or_404(session, system_id)
		await delete_npc_tag(session, tag_id, system_id, current_user.id)
	return Response(status_code=204, headers={"Cache-Control": "no-store"})


# --------------------------------------------------------------------------- #
#  Helpers
# --------------------------------------------------------------------------- #

async def get_system_or_404(session: AsyncSession, system_id: UUID) -> GameSystem:
	system = (
		await session.execute(
			select(GameSystem).options(lazyload("*")).where(GameSystem.id == system_id)
		)
	).scalar_one_or_none()

	if system is None:
		raise CatalogNotFound("Игровая система не найдена.")

	return system
