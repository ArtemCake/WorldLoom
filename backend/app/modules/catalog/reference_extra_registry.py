# backend/app/modules/catalog/reference_extra_registry.py

"""Реестр «остальных» справочников системы для единого CRUD-эндпоинта.

Рас, класс, подкласс и заклинание получили отдельные эндпоинты в ПР-57. Остальные
справочники устроены одинаково (``system_id`` + ``owner_id`` + ``name``/``slug`` +
``visibility_scope`` + ``is_active``), поэтому для них один параметризованный набор
маршрутов ``/game-systems/{system_id}/reference/{kind}``, а различия описаны здесь:
модель, схемы создания/правки и право писать.

``writable=False`` стоит там, где строка не может существовать без связей, которых
у пользователя ещё нет (происхождение требует родителя, существо — размера и типа):
список и карточка доступны, создание закрыто до появления справочников-связок.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Literal, get_args

from pydantic import BaseModel

from backend.app.modules.catalog.models.character_building import Background, Feat, Origin
from backend.app.modules.catalog.models.equipment import Equipment
from backend.app.modules.catalog.models.magic import Ability, DamageType, Effect, MagicSchool
from backend.app.modules.catalog.models.worldbuilding import Creature, Language
from backend.app.modules.catalog.reference_extra_schemas import (
    AbilityCreate,
    AbilityUpdate,
    BackgroundCreate,
    BackgroundUpdate,
    CreatureCreate,
    CreatureUpdate,
    DamageTypeCreate,
    DamageTypeUpdate,
    EffectCreate,
    EffectUpdate,
    EquipmentCreate,
    EquipmentUpdate,
    FeatCreate,
    FeatUpdate,
    LanguageCreate,
    LanguageUpdate,
    MagicSchoolCreate,
    MagicSchoolUpdate,
    OriginCreate,
    OriginUpdate,
)


@dataclass(frozen=True)
class ReferenceKind:
    """Описание одного справочника для generic-сервиса."""

    key: str
    label: str
    model: type
    create_schema: type[BaseModel]
    update_schema: type[BaseModel]
    writable: bool = True


REFERENCE_KINDS: dict[str, ReferenceKind] = {
    "backgrounds": ReferenceKind(
        key="backgrounds",
        label="Предыстория",
        model=Background,
        create_schema=BackgroundCreate,
        update_schema=BackgroundUpdate,
    ),
    "feats": ReferenceKind(
        key="feats",
        label="Черта",
        model=Feat,
        create_schema=FeatCreate,
        update_schema=FeatUpdate,
    ),
    "origins": ReferenceKind(
        key="origins",
        label="Происхождение",
        model=Origin,
        create_schema=OriginCreate,
        update_schema=OriginUpdate,
        writable=False,
    ),
    "equipment": ReferenceKind(
        key="equipment",
        label="Предмет",
        model=Equipment,
        create_schema=EquipmentCreate,
        update_schema=EquipmentUpdate,
    ),
    "magic-schools": ReferenceKind(
        key="magic-schools",
        label="Школа магии",
        model=MagicSchool,
        create_schema=MagicSchoolCreate,
        update_schema=MagicSchoolUpdate,
    ),
    "abilities": ReferenceKind(
        key="abilities",
        label="Способность",
        model=Ability,
        create_schema=AbilityCreate,
        update_schema=AbilityUpdate,
    ),
    "effects": ReferenceKind(
        key="effects",
        label="Эффект",
        model=Effect,
        create_schema=EffectCreate,
        update_schema=EffectUpdate,
    ),
    "languages": ReferenceKind(
        key="languages",
        label="Язык",
        model=Language,
        create_schema=LanguageCreate,
        update_schema=LanguageUpdate,
    ),
    "damage-types": ReferenceKind(
        key="damage-types",
        label="Тип урона",
        model=DamageType,
        create_schema=DamageTypeCreate,
        update_schema=DamageTypeUpdate,
    ),
    "creatures": ReferenceKind(
        key="creatures",
        label="Существо",
        model=Creature,
        create_schema=CreatureCreate,
        update_schema=CreatureUpdate,
        writable=False,
    ),
}

ReferenceKindKey = Literal[
    "backgrounds",
    "feats",
    "origins",
    "equipment",
    "magic-schools",
    "abilities",
    "effects",
    "languages",
    "damage-types",
    "creatures",
]

# Справочники базового набора (ПР-57) заняли собственные маршруты; их здесь нет,
# и повторная регистрация вернула бы лишний способ прочитать те же таблицы.
EXTRA_REFERENCE_KINDS: tuple[str, ...] = get_args(ReferenceKindKey)

__all__ = [
    "EXTRA_REFERENCE_KINDS",
    "REFERENCE_KINDS",
    "ReferenceKind",
    "ReferenceKindKey",
]
