# backend/app/modules/catalog/reference_api.py

"""HTTP API справочных данных (Race, CharacterClass, Spell).

Создаёт, читает, обновляет и удаляет справочные записи в рамках игровой системы.
Видимые данные — только публичные (visibility_scope = "public") + собственные.
Мастер игры видит все записи своей системы.
"""

from __future__ import annotations

from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Query, Response
from sqlalchemy.ext.asyncio import AsyncSession

from backend.app.infrastructure.database.session import get_async_session
from backend.app.modules.auth.dependencies import get_current_user
from backend.app.modules.catalog.http import catalog_operation
from backend.app.modules.catalog.reference_schemas import (
    RaceCreate,
    RaceRead,
    RaceUpdate,
    CharacterClassCreate,
    CharacterClassRead,
    CharacterClassUpdate,
    SpellCreate,
    SpellRead,
    SpellUpdate,
    SubclassCreate,
    SubclassRead,
    SubclassUpdate,
)
from backend.app.modules.catalog.reference_service import (
    create_race,
    create_character_class,
    create_spell,
    create_subclass,
    delete_race,
    delete_character_class,
    delete_spell,
    delete_subclass,
    get_race,
    get_character_class,
    get_spell,
    get_subclass,
    list_races,
    list_character_classes,
    list_spells,
    list_subclasses,
    update_race,
    update_character_class,
    update_spell,
    update_subclass,
)
from backend.app.modules.users.models.user import User
from backend.app.web.csrf import enforce_csrf


SessionDependency = Annotated[AsyncSession, Depends(get_async_session)]
CurrentUser = Annotated[User, Depends(get_current_user)]


router = APIRouter(prefix="/game-systems", tags=["reference-data"])


# =========================================================================== #
#  Race (Расы)
# =========================================================================== #

@router.get(
    "/{system_id}/reference/races",
    response_model=list[RaceRead],
    operation_id="listRaces",
)
async def list_races_endpoint(
    system_id: UUID,
    response: Response,
    session: SessionDependency,
    current_user: CurrentUser,
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
) -> list[RaceRead]:
    response.headers["Cache-Control"] = "no-store"
    async with catalog_operation(session):
        races = await list_races(session, system_id, current_user.id, limit=limit, offset=offset)
        return [RaceRead.model_validate(r) for r in races]


@router.get(
    "/{system_id}/reference/races/{race_id}",
    response_model=RaceRead,
    operation_id="getRace",
)
async def get_race_endpoint(
    system_id: UUID,
    race_id: UUID,
    response: Response,
    session: SessionDependency,
    current_user: CurrentUser,
) -> RaceRead:
    response.headers["Cache-Control"] = "no-store"
    async with catalog_operation(session):
        race = await get_race(session, race_id, system_id, current_user.id)
        return RaceRead.model_validate(race)


@router.post(
    "/{system_id}/reference/races",
    response_model=RaceRead,
    status_code=201,
    operation_id="createRace",
    dependencies=[Depends(enforce_csrf)],
)
async def create_race_endpoint(
    system_id: UUID,
    data: RaceCreate,
    response: Response,
    session: SessionDependency,
    current_user: CurrentUser,
) -> RaceRead:
    response.headers["Cache-Control"] = "no-store"
    async with catalog_operation(session, write=True):
        race = await create_race(session, system_id, current_user.id, data)
        return RaceRead.model_validate(race)


@router.patch(
    "/{system_id}/reference/races/{race_id}",
    response_model=RaceRead,
    operation_id="updateRace",
    dependencies=[Depends(enforce_csrf)],
)
async def update_race_endpoint(
    system_id: UUID,
    race_id: UUID,
    data: RaceUpdate,
    response: Response,
    session: SessionDependency,
    current_user: CurrentUser,
) -> RaceRead:
    response.headers["Cache-Control"] = "no-store"
    async with catalog_operation(session, write=True):
        race = await update_race(session, race_id, system_id, current_user.id, data)
        return RaceRead.model_validate(race)


@router.delete(
    "/{system_id}/reference/races/{race_id}",
    status_code=204,
    operation_id="deleteRace",
    dependencies=[Depends(enforce_csrf)],
)
async def delete_race_endpoint(
    system_id: UUID,
    race_id: UUID,
    response: Response,
    session: SessionDependency,
    current_user: CurrentUser,
) -> Response:
    response.headers["Cache-Control"] = "no-store"
    async with catalog_operation(session, write=True):
        await delete_race(session, race_id, system_id, current_user.id)
    return Response(status_code=204, headers={"Cache-Control": "no-store"})


# =========================================================================== #
#  CharacterClass (Классы персонажей)
# =========================================================================== #

@router.get(
    "/{system_id}/reference/classes",
    response_model=list[CharacterClassRead],
    operation_id="listCharacterClasses",
)
async def list_classes_endpoint(
    system_id: UUID,
    response: Response,
    session: SessionDependency,
    current_user: CurrentUser,
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
) -> list[CharacterClassRead]:
    response.headers["Cache-Control"] = "no-store"
    async with catalog_operation(session):
        classes = await list_character_classes(session, system_id, current_user.id, limit=limit, offset=offset)
        return [CharacterClassRead.model_validate(c) for c in classes]


@router.get(
    "/{system_id}/reference/classes/{class_id}",
    response_model=CharacterClassRead,
    operation_id="getCharacterClass",
)
async def get_class_endpoint(
    system_id: UUID,
    class_id: UUID,
    response: Response,
    session: SessionDependency,
    current_user: CurrentUser,
) -> CharacterClassRead:
    response.headers["Cache-Control"] = "no-store"
    async with catalog_operation(session):
        cls = await get_character_class(session, class_id, system_id, current_user.id)
        return CharacterClassRead.model_validate(cls)


@router.post(
    "/{system_id}/reference/classes",
    response_model=CharacterClassRead,
    status_code=201,
    operation_id="createCharacterClass",
    dependencies=[Depends(enforce_csrf)],
)
async def create_class_endpoint(
    system_id: UUID,
    data: CharacterClassCreate,
    response: Response,
    session: SessionDependency,
    current_user: CurrentUser,
) -> CharacterClassRead:
    response.headers["Cache-Control"] = "no-store"
    async with catalog_operation(session, write=True):
        cls = await create_character_class(session, system_id, current_user.id, data)
        return CharacterClassRead.model_validate(cls)


@router.patch(
    "/{system_id}/reference/classes/{class_id}",
    response_model=CharacterClassRead,
    operation_id="updateCharacterClass",
    dependencies=[Depends(enforce_csrf)],
)
async def update_class_endpoint(
    system_id: UUID,
    class_id: UUID,
    data: CharacterClassUpdate,
    response: Response,
    session: SessionDependency,
    current_user: CurrentUser,
) -> CharacterClassRead:
    response.headers["Cache-Control"] = "no-store"
    async with catalog_operation(session, write=True):
        cls = await update_character_class(session, class_id, system_id, current_user.id, data)
        return CharacterClassRead.model_validate(cls)


@router.delete(
    "/{system_id}/reference/classes/{class_id}",
    status_code=204,
    operation_id="deleteCharacterClass",
    dependencies=[Depends(enforce_csrf)],
)
async def delete_class_endpoint(
    system_id: UUID,
    class_id: UUID,
    response: Response,
    session: SessionDependency,
    current_user: CurrentUser,
) -> Response:
    response.headers["Cache-Control"] = "no-store"
    async with catalog_operation(session, write=True):
        await delete_character_class(session, class_id, system_id, current_user.id)
    return Response(status_code=204, headers={"Cache-Control": "no-store"})


# =========================================================================== #
#  Spell (Заклинания)
# =========================================================================== #

@router.get(
    "/{system_id}/reference/spells",
    response_model=list[SpellRead],
    operation_id="listSpells",
)
async def list_spells_endpoint(
    system_id: UUID,
    response: Response,
    session: SessionDependency,
    current_user: CurrentUser,
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
) -> list[SpellRead]:
    response.headers["Cache-Control"] = "no-store"
    async with catalog_operation(session):
        spells = await list_spells(session, system_id, current_user.id, limit=limit, offset=offset)
        return [SpellRead.model_validate(s) for s in spells]


@router.get(
    "/{system_id}/reference/spells/{spell_id}",
    response_model=SpellRead,
    operation_id="getSpell",
)
async def get_spell_endpoint(
    system_id: UUID,
    spell_id: UUID,
    response: Response,
    session: SessionDependency,
    current_user: CurrentUser,
) -> SpellRead:
    response.headers["Cache-Control"] = "no-store"
    async with catalog_operation(session):
        spell = await get_spell(session, spell_id, system_id, current_user.id)
        return SpellRead.model_validate(spell)


@router.post(
    "/{system_id}/reference/spells",
    response_model=SpellRead,
    status_code=201,
    operation_id="createSpell",
    dependencies=[Depends(enforce_csrf)],
)
async def create_spell_endpoint(
    system_id: UUID,
    data: SpellCreate,
    response: Response,
    session: SessionDependency,
    current_user: CurrentUser,
) -> SpellRead:
    response.headers["Cache-Control"] = "no-store"
    async with catalog_operation(session, write=True):
        spell = await create_spell(session, system_id, current_user.id, data)
        return SpellRead.model_validate(spell)


@router.patch(
    "/{system_id}/reference/spells/{spell_id}",
    response_model=SpellRead,
    operation_id="updateSpell",
    dependencies=[Depends(enforce_csrf)],
)
async def update_spell_endpoint(
    system_id: UUID,
    spell_id: UUID,
    data: SpellUpdate,
    response: Response,
    session: SessionDependency,
    current_user: CurrentUser,
) -> SpellRead:
    response.headers["Cache-Control"] = "no-store"
    async with catalog_operation(session, write=True):
        spell = await update_spell(session, spell_id, system_id, current_user.id, data)
        return SpellRead.model_validate(spell)


@router.delete(
    "/{system_id}/reference/spells/{spell_id}",
    status_code=204,
    operation_id="deleteSpell",
    dependencies=[Depends(enforce_csrf)],
)
async def delete_spell_endpoint(
    system_id: UUID,
    spell_id: UUID,
    response: Response,
    session: SessionDependency,
    current_user: CurrentUser,
) -> Response:
    response.headers["Cache-Control"] = "no-store"
    async with catalog_operation(session, write=True):
        await delete_spell(session, spell_id, system_id, current_user.id)
    return Response(status_code=204, headers={"Cache-Control": "no-store"})


# =========================================================================== #
#  Subclass (Подклассы)
# =========================================================================== #

@router.get(
    "/{system_id}/reference/subclasses",
    response_model=list[SubclassRead],
    operation_id="listSubclasses",
)
async def list_subclasses_endpoint(
    system_id: UUID,
    response: Response,
    session: SessionDependency,
    current_user: CurrentUser,
    class_id: UUID | None = Query(default=None),
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
) -> list[SubclassRead]:
    response.headers["Cache-Control"] = "no-store"
    async with catalog_operation(session):
        subclasses = await list_subclasses(
            session, system_id, current_user.id, class_id=class_id, limit=limit, offset=offset
        )
        return [SubclassRead.model_validate(s) for s in subclasses]


@router.get(
    "/{system_id}/reference/subclasses/{subclass_id}",
    response_model=SubclassRead,
    operation_id="getSubclass",
)
async def get_subclass_endpoint(
    system_id: UUID,
    subclass_id: UUID,
    response: Response,
    session: SessionDependency,
    current_user: CurrentUser,
) -> SubclassRead:
    response.headers["Cache-Control"] = "no-store"
    async with catalog_operation(session):
        subclass = await get_subclass(session, subclass_id, system_id, current_user.id)
        return SubclassRead.model_validate(subclass)


@router.post(
    "/{system_id}/reference/subclasses",
    response_model=SubclassRead,
    status_code=201,
    operation_id="createSubclass",
    dependencies=[Depends(enforce_csrf)],
)
async def create_subclass_endpoint(
    system_id: UUID,
    data: SubclassCreate,
    response: Response,
    session: SessionDependency,
    current_user: CurrentUser,
) -> SubclassRead:
    response.headers["Cache-Control"] = "no-store"
    async with catalog_operation(session, write=True):
        subclass = await create_subclass(session, system_id, current_user.id, data)
        return SubclassRead.model_validate(subclass)


@router.patch(
    "/{system_id}/reference/subclasses/{subclass_id}",
    response_model=SubclassRead,
    operation_id="updateSubclass",
    dependencies=[Depends(enforce_csrf)],
)
async def update_subclass_endpoint(
    system_id: UUID,
    subclass_id: UUID,
    data: SubclassUpdate,
    response: Response,
    session: SessionDependency,
    current_user: CurrentUser,
) -> SubclassRead:
    response.headers["Cache-Control"] = "no-store"
    async with catalog_operation(session, write=True):
        subclass = await update_subclass(session, subclass_id, system_id, current_user.id, data)
        return SubclassRead.model_validate(subclass)


@router.delete(
    "/{system_id}/reference/subclasses/{subclass_id}",
    status_code=204,
    operation_id="deleteSubclass",
    dependencies=[Depends(enforce_csrf)],
)
async def delete_subclass_endpoint(
    system_id: UUID,
    subclass_id: UUID,
    response: Response,
    session: SessionDependency,
    current_user: CurrentUser,
) -> Response:
    response.headers["Cache-Control"] = "no-store"
    async with catalog_operation(session, write=True):
        await delete_subclass(session, subclass_id, system_id, current_user.id)
    return Response(status_code=204, headers={"Cache-Control": "no-store"})
