# backend/app/modules/worlds/api.py

"""HTTP-доступ к игровым мирам: каталог, карточка и изменение.

Публичные миры читаются без входа (ПР-02): ``worlds.service.visible_condition``
для анонимного зрителя оставляет только ``visibility_scope = public``.
Изменение мира требует входа и CSRF-токена.
"""

from __future__ import annotations
from typing import Annotated
from uuid import UUID
from fastapi import APIRouter, Depends, Query, Response
from sqlalchemy.ext.asyncio import AsyncSession
from backend.app.infrastructure.database.session import get_async_session
from backend.app.modules.auth.dependencies import get_current_user, get_optional_user
from backend.app.modules.users.enums import AdminPermission
from backend.app.modules.users.models.user import User
from backend.app.modules.users.permissions import has_admin_permission
from backend.app.modules.worlds import service
from backend.app.modules.worlds.http import world_operation
from backend.app.modules.worlds.schemas import WorldCreate, WorldRead, WorldUpdate
from backend.app.web.csrf import enforce_csrf


SessionDependency = Annotated[AsyncSession, Depends(get_async_session)]
CurrentUser = Annotated[User, Depends(get_current_user)]
OptionalUser = Annotated[User | None, Depends(get_optional_user)]

router = APIRouter(prefix="/worlds", tags=["worlds"])


def _can_manage(user: User | None) -> bool:
	"""Право управления контентом; у анонимного зрителя его нет."""
	if user is None:
		return False

	return has_admin_permission(user.roles, user.admin_permissions, AdminPermission.CONTENT)


@router.get("", response_model=list[WorldRead], operation_id="listWorlds")
async def list_worlds(
	response: Response,
	session: SessionDependency,
	current_user: OptionalUser,
	system_id: UUID | None = Query(default=None),
	search: str | None = Query(default=None, min_length=1, max_length=100),
	unassigned: bool = Query(default=False),
	limit: int = Query(default=50, ge=1, le=200),
	offset: int = Query(default=0, ge=0),
) -> list[WorldRead]:
	"""Каталог миров: фильтр по системе, миры без привязки и поиск."""
	response.headers["Cache-Control"] = "no-store"

	async with world_operation(session):
		worlds = await service.list_worlds(
			session,
			viewer_id=current_user.id if current_user else None,
			can_manage=_can_manage(current_user),
			system_id=system_id,
			search=search,
			only_unassigned=unassigned,
			limit=limit,
			offset=offset,
		)
		return [WorldRead.model_validate(world) for world in worlds]


@router.post("", response_model=WorldRead, status_code=201, operation_id="createWorld", dependencies=[Depends(enforce_csrf)])
async def create_world(data: WorldCreate, response: Response, session: SessionDependency, current_user: CurrentUser) -> WorldRead:
	"""Создать мир; создатель становится владельцем, доступ по умолчанию личный."""
	response.headers["Cache-Control"] = "no-store"

	async with world_operation(session, write=True):
		world = await service.create_world(
			session,
			name=data.name,
			slug=data.slug,
			description=data.description,
			system_id=data.system_id,
			visibility_scope=data.visibility_scope,
			owner_id=current_user.id,
		)
		return WorldRead.model_validate(world)


@router.get("/{world_id}", response_model=WorldRead, operation_id="getWorld")
async def get_world(world_id: UUID, response: Response, session: SessionDependency, current_user: OptionalUser) -> WorldRead:
	response.headers["Cache-Control"] = "no-store"

	async with world_operation(session):
		world = await service.get_world(
			session,
			world_id,
			viewer_id=current_user.id if current_user else None,
			can_manage=_can_manage(current_user),
		)
		return WorldRead.model_validate(world)


@router.patch("/{world_id}", response_model=WorldRead, operation_id="updateWorld", dependencies=[Depends(enforce_csrf)])
async def update_world(world_id: UUID, data: WorldUpdate, response: Response, session: SessionDependency, current_user: CurrentUser) -> WorldRead:
	"""Изменить карточку мира."""
	response.headers["Cache-Control"] = "no-store"

	async with world_operation(session, write=True):
		world = await service.update_world(
			session,
			world_id,
			viewer_id=current_user.id,
			can_manage=_can_manage(current_user),
			name=data.name,
			slug=data.slug,
			description=data.description,
			system_id=data.system_id,
			visibility_scope=data.visibility_scope,
			clear_system=data.clear_system,
		)
		return WorldRead.model_validate(world)


@router.delete("/{world_id}", status_code=204, operation_id="archiveWorld", dependencies=[Depends(enforce_csrf)])
async def archive_world(world_id: UUID, response: Response, session: SessionDependency, current_user: CurrentUser) -> Response:
	"""Снять мир с публикации: новые подключения запрещены, прежние игры сохраняются."""
	response.headers["Cache-Control"] = "no-store"

	async with world_operation(session, write=True):
		await service.deactivate_world(
			session,
			world_id,
			viewer_id=current_user.id,
			can_manage=_can_manage(current_user),
		)

	return Response(status_code=204, headers={"Cache-Control": "no-store"})
