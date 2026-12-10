# backend/app/modules/catalog/reference_extra_api.py

"""Единый HTTP CRUD для «остальных» справочников игровой системы.

Маршруты повторяют форму базового набора (ПР-57), но вид справочника — параметр
пути: ``/game-systems/{system_id}/reference/{kind}``. Базовые виды (``races``,
``classes``, ``spells``, ``subclasses``) сохранили собственные явные маршруты и
подключены раньше, поэтому этот роутер их не перекрывает.

Тело создания и правки принимается как JSON-объект и валидируется схемой вида:
одна функция на вид не нужна, а ответ 422 сохраняет привычный для проекта формат
(``detail`` — список ошибок с ``loc`` и ``msg``).
"""

from __future__ import annotations

from typing import Annotated, Any
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query, Response
from pydantic import ValidationError
from sqlalchemy.ext.asyncio import AsyncSession

from backend.app.infrastructure.database.session import get_async_session
from backend.app.modules.auth.dependencies import get_current_user
from backend.app.modules.catalog.http import catalog_operation
from backend.app.modules.catalog.reference_extra_registry import (
    REFERENCE_KINDS,
    ReferenceKindKey,
)
from backend.app.modules.catalog.reference_extra_schemas import ReferenceItemRead
from backend.app.modules.catalog.reference_extra_service import (
    create_item,
    delete_item,
    get_item,
    list_items,
    update_item,
)
from backend.app.modules.users.models.user import User
from backend.app.web.csrf import enforce_csrf


SessionDependency = Annotated[AsyncSession, Depends(get_async_session)]
CurrentUser = Annotated[User, Depends(get_current_user)]

router = APIRouter(prefix="/game-systems", tags=["reference-data"])


def _kind(kind: str):
    spec = REFERENCE_KINDS.get(kind)

    if spec is None:
        raise HTTPException(status_code=404, detail="Неизвестный справочник.")

    return spec


def _validated(schema, payload: dict[str, Any]):
    try:
        return schema.model_validate(payload)
    except ValidationError as error:
        raise HTTPException(
            status_code=422,
            detail=[
                {"loc": list(item.get("loc", [])), "msg": item.get("msg", "Ошибка валидации")}
                for item in error.errors()
            ],
        ) from None


def _read(item) -> ReferenceItemRead:
    return ReferenceItemRead.model_validate(item)


@router.get(
    "/{system_id}/reference/{kind}",
    response_model=list[ReferenceItemRead],
    operation_id="listReferenceItems",
)
async def list_items_endpoint(
    system_id: UUID,
    kind: ReferenceKindKey,
    response: Response,
    session: SessionDependency,
    current_user: CurrentUser,
    search: str | None = Query(default=None, max_length=200),
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
) -> list[ReferenceItemRead]:
    response.headers["Cache-Control"] = "no-store"
    spec = _kind(kind)

    async with catalog_operation(session):
        items = await list_items(
            session,
            spec,
            system_id,
            current_user.id,
            search=search,
            limit=limit,
            offset=offset,
        )
        return [_read(item) for item in items]


@router.get(
    "/{system_id}/reference/{kind}/{item_id}",
    response_model=ReferenceItemRead,
    operation_id="getReferenceItem",
)
async def get_item_endpoint(
    system_id: UUID,
    kind: ReferenceKindKey,
    item_id: UUID,
    response: Response,
    session: SessionDependency,
    current_user: CurrentUser,
) -> ReferenceItemRead:
    response.headers["Cache-Control"] = "no-store"
    spec = _kind(kind)

    async with catalog_operation(session):
        item = await get_item(session, spec, item_id, system_id, current_user.id)
        return _read(item)


@router.post(
    "/{system_id}/reference/{kind}",
    response_model=ReferenceItemRead,
    status_code=201,
    operation_id="createReferenceItem",
    dependencies=[Depends(enforce_csrf)],
)
async def create_item_endpoint(
    system_id: UUID,
    kind: ReferenceKindKey,
    payload: dict[str, Any],
    response: Response,
    session: SessionDependency,
    current_user: CurrentUser,
) -> ReferenceItemRead:
    response.headers["Cache-Control"] = "no-store"
    spec = _kind(kind)
    data = _validated(spec.create_schema, payload)

    async with catalog_operation(session, write=True):
        item = await create_item(session, spec, system_id, current_user.id, data)
        return _read(item)


@router.patch(
    "/{system_id}/reference/{kind}/{item_id}",
    response_model=ReferenceItemRead,
    operation_id="updateReferenceItem",
    dependencies=[Depends(enforce_csrf)],
)
async def update_item_endpoint(
    system_id: UUID,
    kind: ReferenceKindKey,
    item_id: UUID,
    payload: dict[str, Any],
    response: Response,
    session: SessionDependency,
    current_user: CurrentUser,
) -> ReferenceItemRead:
    response.headers["Cache-Control"] = "no-store"
    spec = _kind(kind)
    data = _validated(spec.update_schema, payload)

    async with catalog_operation(session, write=True):
        item = await update_item(
            session, spec, item_id, system_id, current_user.id, data
        )
        return _read(item)


@router.delete(
    "/{system_id}/reference/{kind}/{item_id}",
    status_code=204,
    operation_id="deleteReferenceItem",
    dependencies=[Depends(enforce_csrf)],
)
async def delete_item_endpoint(
    system_id: UUID,
    kind: ReferenceKindKey,
    item_id: UUID,
    response: Response,
    session: SessionDependency,
    current_user: CurrentUser,
) -> Response:
    response.headers["Cache-Control"] = "no-store"
    spec = _kind(kind)

    async with catalog_operation(session, write=True):
        await delete_item(session, spec, item_id, system_id, current_user.id)

    return Response(status_code=204, headers={"Cache-Control": "no-store"})
