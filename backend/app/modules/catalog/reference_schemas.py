# backend/app/modules/catalog/reference_schemas.py

"""Pydantic-схемы для CRUD справочных данных (Race, CharacterClass, Spell)."""

from __future__ import annotations

from typing import Annotated, Any
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, field_validator


# --------------------------------------------------------------------------- #
#  Race
# --------------------------------------------------------------------------- #

class RaceRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    system_id: UUID
    owner_id: UUID | None = None
    name: str
    slug: str
    description: str | None = None
    size_id: int | None = None
    speed: int
    ability_bonuses: dict[str, int] | None = None
    proficiencies: list[str] | None = None
    is_homebrew: bool
    visibility_scope: str


class RaceCreate(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")

    name: str = Field(min_length=1, max_length=100)
    slug: str = Field(min_length=1, max_length=100, pattern=r"^[a-z0-9]+(?:[-_][a-z0-9]+)*$")
    description: str | None = None
    size_id: int | None = None
    speed: int = Field(default=30, ge=0, le=200)
    ability_bonuses: dict[str, int] | None = None
    proficiencies: list[str] | None = None
    is_homebrew: bool = False
    visibility_scope: str = Field(default="private", pattern=r"^(private|public)$")


class RaceUpdate(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")

    name: str | None = Field(default=None, min_length=1, max_length=100)
    slug: str | None = Field(default=None, min_length=1, max_length=100, pattern=r"^[a-z0-9]+(?:[-_][a-z0-9]+)*$")
    description: str | None = None
    size_id: int | None = None
    speed: int | None = Field(default=None, ge=0, le=200)
    ability_bonuses: dict[str, int] | None = None
    proficiencies: list[str] | None = None
    is_homebrew: bool | None = None
    visibility_scope: str | None = Field(default=None, pattern=r"^(private|public)$")

    @field_validator("name", "slug", mode="before")
    @classmethod
    def reject_explicit_null(cls, value):
        if value is None:
            raise ValueError("Поле не может иметь значение null")
        return value


# --------------------------------------------------------------------------- #
#  CharacterClass
# --------------------------------------------------------------------------- #

class CharacterClassRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    system_id: UUID
    owner_id: UUID | None = None
    name: str
    slug: str
    description: str | None = None
    hit_die: int
    spellcasting_ability: str | None = None
    starting_proficiencies: dict[str, Any] | None = None
    saving_throw_proficiencies: list[str] | None = None
    is_homebrew: bool
    visibility_scope: str


class CharacterClassCreate(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")

    name: str = Field(min_length=1, max_length=100)
    slug: str = Field(min_length=1, max_length=100, pattern=r"^[a-z0-9]+(?:[-_][a-z0-9]+)*$")
    description: str | None = None
    hit_die: int = Field(default=10, ge=1, le=30)
    spellcasting_ability: str | None = Field(default=None, max_length=20)
    starting_proficiencies: dict[str, Any] | None = None
    saving_throw_proficiencies: list[str] | None = None
    is_homebrew: bool = False
    visibility_scope: str = Field(default="private", pattern=r"^(private|public)$")


class CharacterClassUpdate(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")

    name: str | None = Field(default=None, min_length=1, max_length=100)
    slug: str | None = Field(default=None, min_length=1, max_length=100, pattern=r"^[a-z0-9]+(?:[-_][a-z0-9]+)*$")
    description: str | None = None
    hit_die: int | None = Field(default=None, ge=1, le=30)
    spellcasting_ability: str | None = Field(default=None, max_length=20)
    starting_proficiencies: dict[str, Any] | None = None
    saving_throw_proficiencies: list[str] | None = None
    is_homebrew: bool | None = None
    visibility_scope: str | None = Field(default=None, pattern=r"^(private|public)$")

    @field_validator("name", "slug", mode="before")
    @classmethod
    def reject_explicit_null(cls, value):
        if value is None:
            raise ValueError("Поле не может иметь значение null")
        return value


# --------------------------------------------------------------------------- #
#  Spell
# --------------------------------------------------------------------------- #

class SpellRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    system_id: UUID
    owner_id: UUID | None = None
    name: str
    slug: str
    description: str | None = None
    higher_levels: str | None = None
    level: int
    school_id: UUID | None = None
    casting_time: str
    range: str
    components: dict[str, bool]
    duration: str
    is_ritual: bool
    requires_concentration: bool
    classes: list[str] | None = None
    subclasses: list[UUID] | None = None
    effect_json: dict[str, Any] | None = None
    is_homebrew: bool
    visibility_scope: str


class SpellCreate(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")

    name: str = Field(min_length=1, max_length=100)
    slug: str = Field(min_length=1, max_length=100, pattern=r"^[a-z0-9]+(?:[-_][a-z0-9]+)*$")
    description: str | None = None
    higher_levels: str | None = None
    level: int = Field(default=0, ge=0, le=10)
    school_id: UUID | None = None
    casting_time: str = Field(min_length=1, max_length=100)
    range: str = Field(min_length=1, max_length=100)
    components: dict[str, bool] = Field(default={"v": False, "s": False})
    duration: str = Field(min_length=1, max_length=100)
    is_ritual: bool = False
    requires_concentration: bool = False
    classes: list[str] | None = None
    subclasses: list[UUID] | None = None
    effect_json: dict[str, Any] | None = None
    is_homebrew: bool = False
    visibility_scope: str = Field(default="private", pattern=r"^(private|public)$")


class SpellUpdate(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")

    name: str | None = Field(default=None, min_length=1, max_length=100)
    slug: str | None = Field(default=None, min_length=1, max_length=100, pattern=r"^[a-z0-9]+(?:[-_][a-z0-9]+)*$")
    description: str | None = None
    higher_levels: str | None = None
    level: int | None = Field(default=None, ge=0, le=10)
    school_id: UUID | None = None
    casting_time: str | None = Field(default=None, min_length=1, max_length=100)
    range: str | None = Field(default=None, min_length=1, max_length=100)
    components: dict[str, bool] | None = None
    duration: str | None = Field(default=None, min_length=1, max_length=100)
    is_ritual: bool | None = None
    requires_concentration: bool | None = None
    classes: list[str] | None = None
    subclasses: list[UUID] | None = None
    effect_json: dict[str, Any] | None = None
    is_homebrew: bool | None = None
    visibility_scope: str | None = Field(default=None, pattern=r"^(private|public)$")

    @field_validator("name", "slug", mode="before")
    @classmethod
    def reject_explicit_null(cls, value):
        if value is None:
            raise ValueError("Поле не может иметь значение null")
        return value


# --------------------------------------------------------------------------- #
#  Subclass
# --------------------------------------------------------------------------- #

class SubclassRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    class_id: UUID
    system_id: UUID
    owner_id: UUID | None = None
    name: str
    slug: str
    description: str | None = None
    level_unlock: int
    features_json: dict[str, Any] | None = None
    is_homebrew: bool
    visibility_scope: str


class SubclassCreate(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")

    class_id: UUID
    name: str = Field(min_length=1, max_length=100)
    slug: str = Field(min_length=1, max_length=100, pattern=r"^[a-z0-9]+(?:[-_][a-z0-9]+)*$")
    description: str | None = None
    level_unlock: int = Field(default=3, ge=1, le=30)
    features_json: dict[str, Any] | None = None
    is_homebrew: bool = False
    visibility_scope: str = Field(default="private", pattern=r"^(private|public)$")


class SubclassUpdate(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")

    class_id: UUID | None = None
    name: str | None = Field(default=None, min_length=1, max_length=100)
    slug: str | None = Field(default=None, min_length=1, max_length=100, pattern=r"^[a-z0-9]+(?:[-_][a-z0-9]+)*$")
    description: str | None = None
    level_unlock: int | None = Field(default=None, ge=1, le=30)
    features_json: dict[str, Any] | None = None
    is_homebrew: bool | None = None
    visibility_scope: str | None = Field(default=None, pattern=r"^(private|public)$")

    @field_validator("name", "slug", mode="before")
    @classmethod
    def reject_explicit_null(cls, value):
        if value is None:
            raise ValueError("Поле не может иметь значение null")
        return value
