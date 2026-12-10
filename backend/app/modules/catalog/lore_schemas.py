# backend/app/modules/catalog/lore_schemas.py

"""Контракты чтения и записи статей лора."""

from __future__ import annotations

from datetime import datetime
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, field_validator


class LoreEntryRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    system_id: UUID
    owner_id: UUID | None = None
    title: str
    slug: str
    content: str
    entry_type: str
    parent_entry_id: UUID | None = None
    tags_json: list[str] | None = None
    is_homebrew: bool
    visibility_scope: str
    created_at: datetime
    updated_at: datetime


class LoreEntryCreate(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")

    title: str = Field(min_length=1, max_length=255)
    slug: str = Field(min_length=1, max_length=255, pattern=r"^[a-z0-9]+(?:[-_][a-z0-9]+)*$")
    content: str = Field(min_length=1)
    entry_type: str = Field(min_length=1, max_length=50)
    parent_entry_id: UUID | None = None
    tags_json: list[str] | None = None
    is_homebrew: bool = False
    visibility_scope: str = Field(default="private", pattern=r"^(private|public)$")


class LoreEntryUpdate(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")

    title: str | None = Field(default=None, min_length=1, max_length=255)
    slug: str | None = Field(default=None, min_length=1, max_length=255, pattern=r"^[a-z0-9]+(?:[-_][a-z0-9]+)*$")
    content: str | None = Field(default=None, min_length=1)
    entry_type: str | None = Field(default=None, min_length=1, max_length=50)
    parent_entry_id: UUID | None = None
    tags_json: list[str] | None = None
    is_homebrew: bool | None = None
    visibility_scope: str | None = Field(default=None, pattern=r"^(private|public)$")

    @field_validator("title", "slug", "content", "entry_type", mode="before")
    @classmethod
    def reject_explicit_null(cls, value):
        if value is None:
            raise ValueError("Поле не может иметь значение null")
        return value
