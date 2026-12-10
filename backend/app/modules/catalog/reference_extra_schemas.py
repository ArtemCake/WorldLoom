# backend/app/modules/catalog/reference_extra_schemas.py

"""Контроль-контракты справочников, которых нет в базовом наборе (ПР-57).

Базовый CRUD рас, классов, подклассов и заклинаний живёт в ``reference_schemas``.
Здесь — остальные справочники системы: предыстории, черты, происхождения, школы
магии, способности, эффекты, языки, типы урона, снаряжение и бестиарий.

Все они устроены одинаково: ``name``/``slug``/``description`` плюс несколько
специфичных полей, поэтому общие поля вынесены в базовые классы, а каждый вид
добавляет только своё. Лишние ключи запрещены (``extra="forbid"``), чтобы
опечатка в имени поля не превращалась в молчаливо отброшенные данные.

Часть полей есть не у всех таблиц (например, у языков нет ``description``);
сервис применяет только те поля, которые действительно есть у модели, поэтому
общая база безопасна.
"""

from __future__ import annotations

from typing import Any
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, field_validator


SLUG_PATTERN = r"^[a-z0-9]+(?:[-_][a-z0-9]+)*$"
VISIBILITY_PATTERN = r"^(private|public)$"


class ReferenceItemRead(BaseModel):
    """Общая карточка справочника: базовые поля плюс всё остальное как есть.

    ``extra="allow"`` нужен затем, чтобы один и тот же эндпоинт отдавал и speed
    расы, и хит-дайс существа: схема гарантирует базовый набор, а специфика
    таблицы приходит дополнительными полями без отдельной модели на каждый вид.
    """

    model_config = ConfigDict(from_attributes=True, extra="allow")

    id: UUID
    system_id: UUID
    owner_id: UUID | None = None
    name: str
    slug: str
    description: str | None = None
    is_homebrew: bool = False
    visibility_scope: str = "private"
    is_active: bool = True


# --------------------------------------------------------------------------- #
#  Базовые классы создания и правки
# --------------------------------------------------------------------------- #

class ReferenceItemCreate(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")

    name: str = Field(min_length=1, max_length=100)
    slug: str = Field(min_length=1, max_length=100, pattern=SLUG_PATTERN)
    description: str | None = None
    is_homebrew: bool = False
    visibility_scope: str = Field(default="private", pattern=VISIBILITY_PATTERN)


class ReferenceItemUpdate(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")

    name: str | None = Field(default=None, min_length=1, max_length=100)
    slug: str | None = Field(default=None, min_length=1, max_length=100, pattern=SLUG_PATTERN)
    description: str | None = None
    is_homebrew: bool | None = None
    visibility_scope: str | None = Field(default=None, pattern=VISIBILITY_PATTERN)

    @field_validator("name", "slug", mode="before")
    @classmethod
    def reject_explicit_null(cls, value):
        if value is None:
            raise ValueError("Поле не может иметь значение null")

        return value


# --------------------------------------------------------------------------- #
#  Предыстории
# --------------------------------------------------------------------------- #

class BackgroundCreate(ReferenceItemCreate):
    skill_proficiencies: list[str] | None = None
    tool_proficiencies: list[str] | None = None
    feature_name: str | None = Field(default=None, max_length=200)
    feature_description: str | None = None
    starting_equipment: dict[str, Any] | None = None


class BackgroundUpdate(ReferenceItemUpdate):
    skill_proficiencies: list[str] | None = None
    tool_proficiencies: list[str] | None = None
    feature_name: str | None = Field(default=None, max_length=200)
    feature_description: str | None = None
    starting_equipment: dict[str, Any] | None = None


# --------------------------------------------------------------------------- #
#  Черты
# --------------------------------------------------------------------------- #

class FeatCreate(ReferenceItemCreate):
    ability_increase: dict[str, Any] | None = None
    prerequisites: dict[str, Any] | None = None


class FeatUpdate(ReferenceItemUpdate):
    ability_increase: dict[str, Any] | None = None
    prerequisites: dict[str, Any] | None = None


# --------------------------------------------------------------------------- #
#  Происхождения
# --------------------------------------------------------------------------- #

class OriginCreate(ReferenceItemCreate):
    # Колонка origins.origin_id NOT NULL (самоссылка) — без неё строка не создастся.
    origin_id: UUID
    race_id: UUID | None = None
    background_id: UUID | None = None
    ability_bonuses: dict[str, Any] | None = None
    proficiencies: dict[str, Any] | None = None
    starting_equipment: dict[str, Any] | None = None


class OriginUpdate(ReferenceItemUpdate):
    origin_id: UUID | None = None
    race_id: UUID | None = None
    background_id: UUID | None = None
    ability_bonuses: dict[str, Any] | None = None
    proficiencies: dict[str, Any] | None = None
    starting_equipment: dict[str, Any] | None = None


# --------------------------------------------------------------------------- #
#  Снаряжение
# --------------------------------------------------------------------------- #

class EquipmentCreate(ReferenceItemCreate):
    item_type_id: int = Field(ge=1)
    rarity_id: int | None = Field(default=None, ge=1)
    weight: float | None = Field(default=None, ge=0, le=100000)
    cost: dict[str, Any] | None = None
    properties_json: dict[str, Any] | None = None


class EquipmentUpdate(ReferenceItemUpdate):
    item_type_id: int | None = Field(default=None, ge=1)
    rarity_id: int | None = Field(default=None, ge=1)
    weight: float | None = Field(default=None, ge=0, le=100000)
    cost: dict[str, Any] | None = None
    properties_json: dict[str, Any] | None = None


# --------------------------------------------------------------------------- #
#  Школы магии
# --------------------------------------------------------------------------- #

class MagicSchoolCreate(ReferenceItemCreate):
    is_forbidden_in_setting: bool = False
    lore_restrictions: str | None = None
    color_theme: str | None = Field(default=None, max_length=30)


class MagicSchoolUpdate(ReferenceItemUpdate):
    is_forbidden_in_setting: bool | None = None
    lore_restrictions: str | None = None
    color_theme: str | None = Field(default=None, max_length=30)


# --------------------------------------------------------------------------- #
#  Способности
# --------------------------------------------------------------------------- #

class AbilityCreate(ReferenceItemCreate):
    activation_type: str = Field(min_length=1, max_length=50)
    uses_per_day: int | None = Field(default=None, ge=0, le=999)
    recharge_condition: str | None = Field(default=None, max_length=100)
    prerequisites: dict[str, Any] | None = None
    effect_json: dict[str, Any] | None = None


class AbilityUpdate(ReferenceItemUpdate):
    activation_type: str | None = Field(default=None, min_length=1, max_length=50)
    uses_per_day: int | None = Field(default=None, ge=0, le=999)
    recharge_condition: str | None = Field(default=None, max_length=100)
    prerequisites: dict[str, Any] | None = None
    effect_json: dict[str, Any] | None = None


# --------------------------------------------------------------------------- #
#  Эффекты
# --------------------------------------------------------------------------- #

class EffectCreate(ReferenceItemCreate):
    effect_type: str = Field(min_length=1, max_length=50)
    targets: dict[str, Any] | None = None
    value: int | None = Field(default=None, ge=-100000, le=100000)
    dice_formula: str | None = Field(default=None, max_length=100)
    damage_type_id: UUID | None = None
    duration_type: str | None = Field(default=None, max_length=50)
    duration_value: int | None = Field(default=None, ge=0, le=100000)
    concentration_required: bool = False


class EffectUpdate(ReferenceItemUpdate):
    effect_type: str | None = Field(default=None, min_length=1, max_length=50)
    targets: dict[str, Any] | None = None
    value: int | None = Field(default=None, ge=-100000, le=100000)
    dice_formula: str | None = Field(default=None, max_length=100)
    damage_type_id: UUID | None = None
    duration_type: str | None = Field(default=None, max_length=50)
    duration_value: int | None = Field(default=None, ge=0, le=100000)
    concentration_required: bool | None = None


# --------------------------------------------------------------------------- #
#  Языки
# --------------------------------------------------------------------------- #

class LanguageCreate(ReferenceItemCreate):
    script: str | None = Field(default=None, max_length=100)
    is_standard: bool = True
    is_secret: bool = False


class LanguageUpdate(ReferenceItemUpdate):
    script: str | None = Field(default=None, max_length=100)
    is_standard: bool | None = None
    is_secret: bool | None = None


# --------------------------------------------------------------------------- #
#  Типы урона
# --------------------------------------------------------------------------- #

class DamageTypeCreate(ReferenceItemCreate):
    icon_url: str | None = Field(default=None, max_length=500)


class DamageTypeUpdate(ReferenceItemUpdate):
    icon_url: str | None = Field(default=None, max_length=500)


# --------------------------------------------------------------------------- #
#  Бестиарий
# --------------------------------------------------------------------------- #

class CreatureCreate(ReferenceItemCreate):
    size_id: int = Field(ge=1)
    type_id: UUID
    alignment: str | None = Field(default=None, max_length=100)
    armor_class: int = Field(default=10, ge=0, le=1000)
    armor_type_id: int | None = Field(default=None, ge=1)
    hit_points: int = Field(default=1, ge=0, le=100000)
    hit_dice: str | None = Field(default=None, max_length=100)
    speed_json: dict[str, Any] | None = None
    ability_scores: dict[str, Any] | None = None
    saves_json: dict[str, Any] | None = None
    skills_json: dict[str, Any] | None = None
    vulnerabilities: list[str] | None = None
    resistances: list[str] | None = None
    immunities: list[str] | None = None
    condition_immunities: list[str] | None = None
    senses_json: dict[str, Any] | None = None
    languages: list[str] | None = None
    challenge_rating: float = Field(default=0, ge=0, le=1000)
    experience_reward: int = Field(default=0, ge=0, le=100000000)


class CreatureUpdate(ReferenceItemUpdate):
    size_id: int | None = Field(default=None, ge=1)
    type_id: UUID | None = None
    alignment: str | None = Field(default=None, max_length=100)
    armor_class: int | None = Field(default=None, ge=0, le=1000)
    armor_type_id: int | None = Field(default=None, ge=1)
    hit_points: int | None = Field(default=None, ge=0, le=100000)
    hit_dice: str | None = Field(default=None, max_length=100)
    speed_json: dict[str, Any] | None = None
    ability_scores: dict[str, Any] | None = None
    saves_json: dict[str, Any] | None = None
    skills_json: dict[str, Any] | None = None
    vulnerabilities: list[str] | None = None
    resistances: list[str] | None = None
    immunities: list[str] | None = None
    condition_immunities: list[str] | None = None
    senses_json: dict[str, Any] | None = None
    languages: list[str] | None = None
    challenge_rating: float | None = Field(default=None, ge=0, le=1000)
    experience_reward: int | None = Field(default=None, ge=0, le=100000000)
