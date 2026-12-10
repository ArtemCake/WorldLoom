# backend/app/modules/catalog/reference_extra_service.py

"""Generic CRUD для справочников, описанных в ``reference_extra_registry``.

Правила те же, что у базового набора (ПР-57):

* читаются только активные записи системы;
* игрок видит публичные и свои, мастер системы — все записи своей системы;
* менять и удалять запись может её владелец или мастер системы;
* удаление мягкое (``is_active = False``), чтобы не рвать ссылки персонажей.

Сервис не знает про HTTP: ошибки — ``CatalogNotFound``/``CatalogConflict``, их
переводит в 404/409 обёртка ``catalog_operation``.
"""

from __future__ import annotations

from uuid import UUID

from sqlalchemy import or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from backend.app.modules.catalog.errors import CatalogConflict, CatalogNotFound
from backend.app.modules.catalog.npc_api import get_system_or_404
from backend.app.modules.catalog.reference_extra_registry import ReferenceKind
from backend.app.modules.game_systems.models.game_systems import GameSystem


def _supports(model: type, field: str) -> bool:
    return hasattr(model, field)


def _visible_conditions(kind: ReferenceKind, system: GameSystem, viewer_id: UUID) -> list:
    """Условия выборки: система + активность + видимость для конкретного зрителя."""

    model = kind.model
    conditions = [model.system_id == system.id, model.is_active.is_(True)]

    is_master = system.owner_id == viewer_id

    if not is_master and _supports(model, "visibility_scope"):
        conditions.append(
            or_(model.visibility_scope == "public", model.owner_id == viewer_id)
        )

    return conditions


def _search_conditions(kind: ReferenceKind, search: str) -> list:
    pattern = f"%{search.strip()}%"
    model = kind.model
    conditions = [model.name.ilike(pattern), model.slug.ilike(pattern)]

    if _supports(model, "description"):
        conditions.append(model.description.ilike(pattern))

    return [or_(*conditions)]


async def list_items(
    session: AsyncSession,
    kind: ReferenceKind,
    system_id: UUID,
    viewer_id: UUID,
    *,
    search: str | None = None,
    limit: int = 50,
    offset: int = 0,
) -> list:
    system = await get_system_or_404(session, system_id)
    model = kind.model

    stmt = (
        select(model)
        .where(*_visible_conditions(kind, system, viewer_id))
        .order_by(model.name)
        .limit(limit)
        .offset(offset)
    )

    if search and search.strip():
        stmt = stmt.where(*_search_conditions(kind, search))

    result = await session.execute(stmt)
    return list(result.scalars().all())


async def get_item(
    session: AsyncSession,
    kind: ReferenceKind,
    item_id: UUID,
    system_id: UUID,
    viewer_id: UUID,
) -> object:
    system = await get_system_or_404(session, system_id)
    model = kind.model

    stmt = select(model).where(
        model.id == item_id,
        *_visible_conditions(kind, system, viewer_id),
    )
    item = (await session.execute(stmt)).scalar_one_or_none()

    if item is None:
        raise CatalogNotFound("Запись справочника не найдена.")

    return item


async def _get_editable(
    session: AsyncSession,
    kind: ReferenceKind,
    item_id: UUID,
    system_id: UUID,
    viewer_id: UUID,
) -> tuple[object, GameSystem]:
    system = await get_system_or_404(session, system_id)
    model = kind.model

    stmt = select(model).where(model.id == item_id, model.system_id == system.id)
    item = (await session.execute(stmt)).scalar_one_or_none()

    if item is None:
        raise CatalogNotFound("Запись справочника не найдена.")

    owner_id = getattr(item, "owner_id", None)
    can_write = owner_id == viewer_id or system.owner_id == viewer_id

    if not can_write:
        raise CatalogConflict("Нет прав на изменение этой записи.")

    return item, system


async def create_item(
    session: AsyncSession,
    kind: ReferenceKind,
    system_id: UUID,
    owner_id: UUID,
    payload,
) -> object:
    system = await get_system_or_404(session, system_id)

    if not kind.writable:
        raise CatalogConflict(f"Создание справочника «{kind.label}» пока недоступно.")

    values = payload.model_dump()
    filtered = {key: value for key, value in values.items() if _supports(kind.model, key)}

    item = kind.model(system_id=system.id, owner_id=owner_id, **filtered)

    session.add(item)
    await session.flush()
    return item


async def update_item(
    session: AsyncSession,
    kind: ReferenceKind,
    item_id: UUID,
    system_id: UUID,
    viewer_id: UUID,
    payload,
) -> object:
    item, _system = await _get_editable(session, kind, item_id, system_id, viewer_id)

    values = payload.model_dump(exclude_unset=True)
    for key, value in values.items():
        if _supports(kind.model, key):
            setattr(item, key, value)

    await session.flush()
    return item


async def delete_item(
    session: AsyncSession,
    kind: ReferenceKind,
    item_id: UUID,
    system_id: UUID,
    viewer_id: UUID,
) -> None:
    item, _system = await _get_editable(session, kind, item_id, system_id, viewer_id)

    item.is_active = False
    await session.flush()
