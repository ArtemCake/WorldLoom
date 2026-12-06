# backend/app/modules/game_systems/schemas/game_system_copy.py

"""Схемы независимой копии и связанной производной игровой системы (§14.1).

Операции различаются требуемым правом и сохраняемым видом происхождения:
``copy`` — независимая копия, ``derive`` — производная, хранящая связь с
источником. Обе создают собственную карточку с собственным черновиком и
соблазном владельца, поэтому права на оригинал не переходят.
"""

from __future__ import annotations
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field


class GameSystemCopyWrite(BaseModel):
    """Желаемые название и код копии.

    Пустое поле означает «подобрать автоматически» из названия и кода
    источника: ``name`` и ``slug`` карточки уникальны глобально, поэтому
    повтор операции не должен требовать ручного переименования.
    """

    model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")

    name: str | None = Field(default=None, min_length=1, max_length=100)
    slug: str | None = Field(default=None, min_length=1, max_length=100)


class GameSystemCopyRead(BaseModel):
    """Созданная карточка и её связь с источником."""

    system_id: UUID
    origin_system_id: UUID
    origin_kind: Literal["copy", "derive"]
    name: str
    slug: str
    visibility_scope: str
    #: Ревизия перенесённого черновика; ``None`` — у источника черновика нет.
    draft_revision: int | None = None
