# backend/app/modules/users/schemas/friends.py

"""Контракты списка друзей и заявок в друзья."""

from __future__ import annotations

from datetime import datetime
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field


class FriendRead(BaseModel):
    """Профиль друга в списке."""

    model_config = ConfigDict(from_attributes=True)

    user_id: UUID
    nickname: str
    avatar_url: str | None = None
    status: str
    since: datetime


class FriendRequestRead(BaseModel):
    """Заявка в друзья: отправитель и получатель."""

    model_config = ConfigDict(from_attributes=True)

    from_user_id: UUID
    from_nickname: str
    from_avatar_url: str | None = None
    to_user_id: UUID
    to_nickname: str
    status: str
    created_at: datetime


class FriendCandidateRead(BaseModel):
    """Кандидат в друзья из поиска по никнейму (без служебных полей профиля)."""

    model_config = ConfigDict(from_attributes=True)

    user_id: UUID
    nickname: str
    avatar_url: str | None = None


class FriendRequestCreate(BaseModel):
    """Тело заявки: только идентификатор адресата."""

    model_config = ConfigDict(extra="forbid")

    friend_user_id: UUID


class FriendDecision(BaseModel):
    """Подтверждение решения по заявке."""

    model_config = ConfigDict(extra="forbid")

    friend_user_id: UUID
