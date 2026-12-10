# backend/app/modules/catalog/reference_service.py

"""CRUD-сервис для справочных данных (Race, CharacterClass, Spell).

Каждая сущность привязана к игровой системе (`system_id`).
Видимость: мастер системы видит все, игрок — только публичные + собственные.
"""

from __future__ import annotations

from uuid import UUID

from sqlalchemy import delete, or_, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import lazyload

from backend.app.modules.catalog.errors import CatalogConflict, CatalogNotFound
from backend.app.modules.catalog.models.character_building import (
    Race,
    CharacterClass,
    Subclass,
)
from backend.app.modules.catalog.models.magic import Spell
from backend.app.modules.catalog.reference_schemas import (
    RaceCreate,
    RaceUpdate,
    CharacterClassCreate,
    CharacterClassUpdate,
    SpellCreate,
    SpellUpdate,
    SubclassCreate,
    SubclassUpdate,
)
from backend.app.modules.users.models.user import User


# =========================================================================== #
#  Race
# =========================================================================== #

async def list_races(
    session: AsyncSession,
    system_id: UUID,
    viewer_id: UUID,
    *,
    limit: int = 50,
    offset: int = 0,
) -> list[Race]:
    stmt = (
        select(Race)
        .where(
            Race.system_id == system_id,
            Race.is_active.is_(True),
            or_(Race.visibility_scope == "public", Race.owner_id == viewer_id),
        )
        .order_by(Race.name)
        .limit(limit)
        .offset(offset)
    )
    result = await session.execute(stmt)
    return list(result.scalars().all())


async def get_race(
    session: AsyncSession,
    race_id: UUID,
    system_id: UUID,
    viewer_id: UUID,
) -> Race:
    stmt = (
        select(Race)
        .where(
            Race.id == race_id,
            Race.system_id == system_id,
            Race.is_active.is_(True),
            or_(Race.visibility_scope == "public", Race.owner_id == viewer_id),
        )
    )
    result = await session.execute(stmt)
    race = result.scalar_one_or_none()
    if race is None:
        raise CatalogNotFound("Раса не найдена.")
    return race


async def _get_owned_race(
    session: AsyncSession,
    race_id: UUID,
    system_id: UUID,
    owner_id: UUID,
) -> Race:
    stmt = select(Race).where(
        Race.id == race_id,
        Race.system_id == system_id,
    )
    race = (await session.execute(stmt)).scalar_one_or_none()
    if race is None:
        raise CatalogNotFound("Раса не найдена.")
    if race.owner_id != owner_id:
        raise CatalogConflict("Нет прав на изменение этой расы.")
    return race


async def create_race(
    session: AsyncSession,
    system_id: UUID,
    owner_id: UUID,
    data: RaceCreate,
) -> Race:
    race = Race(
        system_id=system_id,
        owner_id=owner_id,
        name=data.name,
        slug=data.slug,
        description=data.description,
        size_id=data.size_id,
        speed=data.speed,
        ability_bonuses=data.ability_bonuses,
        proficiencies=data.proficiencies,
        is_homebrew=data.is_homebrew,
        visibility_scope=data.visibility_scope,
    )
    session.add(race)
    await session.flush()
    return race


async def update_race(
    session: AsyncSession,
    race_id: UUID,
    system_id: UUID,
    owner_id: UUID,
    data: RaceUpdate,
) -> Race:
    race = await _get_owned_race(session, race_id, system_id, owner_id)
    changes = data.model_dump(exclude_unset=True)
    if not changes:
        return race
    for key, value in changes.items():
        setattr(race, key, value)
    await session.flush()
    return race


async def delete_race(
    session: AsyncSession,
    race_id: UUID,
    system_id: UUID,
    owner_id: UUID,
) -> None:
    race = await _get_owned_race(session, race_id, system_id, owner_id)
    race.is_active = False
    await session.flush()


# =========================================================================== #
#  CharacterClass
# =========================================================================== #

async def list_character_classes(
    session: AsyncSession,
    system_id: UUID,
    viewer_id: UUID,
    *,
    limit: int = 50,
    offset: int = 0,
) -> list[CharacterClass]:
    stmt = (
        select(CharacterClass)
        .where(
            CharacterClass.system_id == system_id,
            CharacterClass.is_active.is_(True),
            or_(CharacterClass.visibility_scope == "public", CharacterClass.owner_id == viewer_id),
        )
        .order_by(CharacterClass.name)
        .limit(limit)
        .offset(offset)
    )
    result = await session.execute(stmt)
    return list(result.scalars().all())


async def get_character_class(
    session: AsyncSession,
    class_id: UUID,
    system_id: UUID,
    viewer_id: UUID,
) -> CharacterClass:
    stmt = (
        select(CharacterClass)
        .where(
            CharacterClass.id == class_id,
            CharacterClass.system_id == system_id,
            CharacterClass.is_active.is_(True),
            or_(CharacterClass.visibility_scope == "public", CharacterClass.owner_id == viewer_id),
        )
    )
    result = await session.execute(stmt)
    cls = result.scalar_one_or_none()
    if cls is None:
        raise CatalogNotFound("Класс не найден.")
    return cls


async def _get_owned_class(
    session: AsyncSession,
    class_id: UUID,
    system_id: UUID,
    owner_id: UUID,
) -> CharacterClass:
    stmt = select(CharacterClass).where(
        CharacterClass.id == class_id,
        CharacterClass.system_id == system_id,
    )
    cls = (await session.execute(stmt)).scalar_one_or_none()
    if cls is None:
        raise CatalogNotFound("Класс не найден.")
    if cls.owner_id != owner_id:
        raise CatalogConflict("Нет прав на изменение этого класса.")
    return cls


async def create_character_class(
    session: AsyncSession,
    system_id: UUID,
    owner_id: UUID,
    data: CharacterClassCreate,
) -> CharacterClass:
    cls = CharacterClass(
        system_id=system_id,
        owner_id=owner_id,
        name=data.name,
        slug=data.slug,
        description=data.description,
        hit_die=data.hit_die,
        spellcasting_ability=data.spellcasting_ability,
        starting_proficiencies=data.starting_proficiencies,
        saving_throw_proficiencies=data.saving_throw_proficiencies,
        is_homebrew=data.is_homebrew,
        visibility_scope=data.visibility_scope,
    )
    session.add(cls)
    await session.flush()
    return cls


async def update_character_class(
    session: AsyncSession,
    class_id: UUID,
    system_id: UUID,
    owner_id: UUID,
    data: CharacterClassUpdate,
) -> CharacterClass:
    cls = await _get_owned_class(session, class_id, system_id, owner_id)
    changes = data.model_dump(exclude_unset=True)
    if not changes:
        return cls
    for key, value in changes.items():
        setattr(cls, key, value)
    await session.flush()
    return cls


async def delete_character_class(
    session: AsyncSession,
    class_id: UUID,
    system_id: UUID,
    owner_id: UUID,
) -> None:
    cls = await _get_owned_class(session, class_id, system_id, owner_id)
    cls.is_active = False
    await session.flush()


# =========================================================================== #
#  Spell
# =========================================================================== #

async def list_spells(
    session: AsyncSession,
    system_id: UUID,
    viewer_id: UUID,
    *,
    limit: int = 50,
    offset: int = 0,
) -> list[Spell]:
    stmt = (
        select(Spell)
        .where(
            Spell.system_id == system_id,
            Spell.is_active.is_(True),
            or_(Spell.visibility_scope == "public", Spell.owner_id == viewer_id),
        )
        .order_by(Spell.name)
        .limit(limit)
        .offset(offset)
    )
    result = await session.execute(stmt)
    return list(result.scalars().all())


async def get_spell(
    session: AsyncSession,
    spell_id: UUID,
    system_id: UUID,
    viewer_id: UUID,
) -> Spell:
    stmt = (
        select(Spell)
        .where(
            Spell.id == spell_id,
            Spell.system_id == system_id,
            Spell.is_active.is_(True),
            or_(Spell.visibility_scope == "public", Spell.owner_id == viewer_id),
        )
    )
    result = await session.execute(stmt)
    spell = result.scalar_one_or_none()
    if spell is None:
        raise CatalogNotFound("Заклинание не найдено.")
    return spell


async def _get_owned_spell(
    session: AsyncSession,
    spell_id: UUID,
    system_id: UUID,
    owner_id: UUID,
) -> Spell:
    stmt = select(Spell).where(
        Spell.id == spell_id,
        Spell.system_id == system_id,
    )
    spell = (await session.execute(stmt)).scalar_one_or_none()
    if spell is None:
        raise CatalogNotFound("Заклинание не найдено.")
    if spell.owner_id != owner_id:
        raise CatalogConflict("Нет прав на изменение этого заклинания.")
    return spell


async def create_spell(
    session: AsyncSession,
    system_id: UUID,
    owner_id: UUID,
    data: SpellCreate,
) -> Spell:
    spell = Spell(
        system_id=system_id,
        owner_id=owner_id,
        name=data.name,
        slug=data.slug,
        description=data.description,
        higher_levels=data.higher_levels,
        level=data.level,
        school_id=data.school_id,
        casting_time=data.casting_time,
        range=data.range,
        components=data.components,
        duration=data.duration,
        is_ritual=data.is_ritual,
        requires_concentration=data.requires_concentration,
        classes=data.classes,
        subclasses=data.subclasses,
        effect_json=data.effect_json,
        is_homebrew=data.is_homebrew,
        visibility_scope=data.visibility_scope,
    )
    session.add(spell)
    await session.flush()
    return spell


async def update_spell(
    session: AsyncSession,
    spell_id: UUID,
    system_id: UUID,
    owner_id: UUID,
    data: SpellUpdate,
) -> Spell:
    spell = await _get_owned_spell(session, spell_id, system_id, owner_id)
    changes = data.model_dump(exclude_unset=True)
    if not changes:
        return spell
    for key, value in changes.items():
        setattr(spell, key, value)
    await session.flush()
    return spell


async def delete_spell(
    session: AsyncSession,
    spell_id: UUID,
    system_id: UUID,
    owner_id: UUID,
) -> None:
    spell = await _get_owned_spell(session, spell_id, system_id, owner_id)
    spell.is_active = False
    await session.flush()


# =========================================================================== #
#  Subclass
# =========================================================================== #

async def _load_parent_class(session: AsyncSession, class_id: UUID, system_id: UUID, actor_id: UUID) -> CharacterClass:
    """Родительский класс должен существовать в системе и быть доступен актору."""
    parent = (
        await session.execute(
            select(CharacterClass)
            .options(lazyload("*"))
            .where(
                CharacterClass.id == class_id,
                CharacterClass.system_id == system_id,
                CharacterClass.is_active.is_(True),
                or_(CharacterClass.visibility_scope == "public", CharacterClass.owner_id == actor_id),
            )
        )
    ).scalar_one_or_none()

    if parent is None:
        raise CatalogNotFound("Родительский класс не найден или недоступен.")

    return parent


async def list_subclasses(
    session: AsyncSession,
    system_id: UUID,
    viewer_id: UUID,
    *,
    class_id: UUID | None = None,
    limit: int = 50,
    offset: int = 0,
) -> list[Subclass]:
    conditions = [
        Subclass.system_id == system_id,
        Subclass.is_active.is_(True),
        or_(Subclass.visibility_scope == "public", Subclass.owner_id == viewer_id),
    ]

    if class_id is not None:
        conditions.append(Subclass.class_id == class_id)

    stmt = (
        select(Subclass)
        .options(lazyload("*"))
        .where(*conditions)
        .order_by(Subclass.name)
        .limit(limit)
        .offset(offset)
    )
    result = await session.execute(stmt)
    return list(result.scalars().all())


async def get_subclass(
    session: AsyncSession,
    subclass_id: UUID,
    system_id: UUID,
    viewer_id: UUID,
) -> Subclass:
    stmt = (
        select(Subclass)
        .options(lazyload("*"))
        .where(
            Subclass.id == subclass_id,
            Subclass.system_id == system_id,
            Subclass.is_active.is_(True),
            or_(Subclass.visibility_scope == "public", Subclass.owner_id == viewer_id),
        )
    )
    subclass = (await session.execute(stmt)).scalar_one_or_none()

    if subclass is None:
        raise CatalogNotFound("Подкласс не найден.")

    return subclass


async def _get_owned_subclass(
    session: AsyncSession,
    subclass_id: UUID,
    system_id: UUID,
    owner_id: UUID,
) -> Subclass:
    stmt = (
        select(Subclass)
        .options(lazyload("*"))
        .where(Subclass.id == subclass_id, Subclass.system_id == system_id)
    )
    subclass = (await session.execute(stmt)).scalar_one_or_none()

    if subclass is None:
        raise CatalogNotFound("Подкласс не найден.")

    if subclass.owner_id != owner_id:
        raise CatalogConflict("Нет прав на изменение этого подкласса.")

    return subclass


async def create_subclass(
    session: AsyncSession,
    system_id: UUID,
    owner_id: UUID,
    data: SubclassCreate,
) -> Subclass:
    await _load_parent_class(session, data.class_id, system_id, owner_id)

    subclass = Subclass(
        class_id=data.class_id,
        system_id=system_id,
        owner_id=owner_id,
        name=data.name,
        slug=data.slug,
        description=data.description,
        level_unlock=data.level_unlock,
        features_json=data.features_json,
        is_homebrew=data.is_homebrew,
        visibility_scope=data.visibility_scope,
    )
    session.add(subclass)
    await session.flush()
    return subclass


async def update_subclass(
    session: AsyncSession,
    subclass_id: UUID,
    system_id: UUID,
    owner_id: UUID,
    data: SubclassUpdate,
) -> Subclass:
    subclass = await _get_owned_subclass(session, subclass_id, system_id, owner_id)
    changes = data.model_dump(exclude_unset=True)

    if not changes:
        return subclass

    if "class_id" in changes:
        await _load_parent_class(session, changes["class_id"], system_id, owner_id)

    for key, value in changes.items():
        setattr(subclass, key, value)

    await session.flush()
    return subclass


async def delete_subclass(
    session: AsyncSession,
    subclass_id: UUID,
    system_id: UUID,
    owner_id: UUID,
) -> None:
    subclass = await _get_owned_subclass(session, subclass_id, system_id, owner_id)
    subclass.is_active = False
    await session.flush()
