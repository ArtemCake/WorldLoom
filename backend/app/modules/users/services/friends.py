# backend/app/modules/users/services/friends.py

"""Заявки в друзья и список друзей.

Связь в таблице ``friends`` направленная: пара ``(user_id, friend_user_id)``
со статусом ``pending`` или ``accepted``. Дружба считается состоявшейся, когда
есть строка со статусом ``accepted``; подтверждение оформляет обе стороны,
чтобы список друзей был симметричным.
"""

from __future__ import annotations

from uuid import UUID

from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import aliased, lazyload

from backend.app.modules.users.errors import (
    FriendConflict,
    FriendNotFound,
    SelfFriendForbidden,
)
from backend.app.modules.users.models.friendship import Friendship
from backend.app.modules.users.models.user import User
from backend.app.modules.users.schemas.friends import FriendRead, FriendRequestRead


async def _load_active_user(session: AsyncSession, user_id: UUID) -> User:
    user = (
        await session.execute(
            select(User)
            .options(lazyload("*"))
            .where(User.id == user_id, User.is_active.is_(True))
        )
    ).scalar_one_or_none()

    if user is None:
        raise FriendNotFound("Пользователь не найден.")

    return user


async def _find_link(session: AsyncSession, user_id: UUID, friend_user_id: UUID) -> Friendship | None:
    return (
        await session.execute(
            select(Friendship)
            .options(lazyload("*"))
            .where(
                Friendship.user_id == user_id,
                Friendship.friend_user_id == friend_user_id,
            )
        )
    ).scalar_one_or_none()


async def request_friendship(session: AsyncSession, user_id: UUID, friend_user_id: UUID) -> Friendship:
    """Отправить заявку. Повтор и зеркальная заявка отклоняются."""
    if user_id == friend_user_id:
        raise SelfFriendForbidden()

    await _load_active_user(session, friend_user_id)

    existing = await session.execute(
        select(Friendship)
        .options(lazyload("*"))
        .where(
            ((Friendship.user_id == user_id) & (Friendship.friend_user_id == friend_user_id))
            | ((Friendship.user_id == friend_user_id) & (Friendship.friend_user_id == user_id))
        )
    )

    if existing.scalars().first() is not None:
        raise FriendConflict("Заявка или дружба уже существует.")

    link = Friendship(user_id=user_id, friend_user_id=friend_user_id, status="pending")
    session.add(link)
    await session.flush()
    return link


async def accept_friendship(session: AsyncSession, user_id: UUID, from_user_id: UUID) -> Friendship:
    """Принять входящую заявку и оформить ответнуюaccepted-строку."""
    link = await _find_link(session, from_user_id, user_id)

    if link is None or link.status != "pending":
        raise FriendNotFound("Заявка не найдена.")

    await _load_active_user(session, from_user_id)

    link.status = "accepted"

    reverse = await _find_link(session, user_id, from_user_id)

    if reverse is None:
        session.add(
            Friendship(user_id=user_id, friend_user_id=from_user_id, status="accepted")
        )
    else:
        reverse.status = "accepted"

    await session.flush()
    return link


async def decline_friend_request(session: AsyncSession, user_id: UUID, from_user_id: UUID) -> None:
    """Отклонить входящую заявку: строка удаляется."""
    result = await session.execute(
        delete(Friendship).where(
            Friendship.user_id == from_user_id,
            Friendship.friend_user_id == user_id,
            Friendship.status == "pending",
        )
    )

    if result.rowcount == 0:
        raise FriendNotFound("Заявка не найдена.")


async def cancel_friend_request(session: AsyncSession, user_id: UUID, target_id: UUID) -> None:
    """Отозвать собственную неоткрытую заявку."""
    result = await session.execute(
        delete(Friendship).where(
            Friendship.user_id == user_id,
            Friendship.friend_user_id == target_id,
            Friendship.status == "pending",
        )
    )

    if result.rowcount == 0:
        raise FriendNotFound("Заявка не найдена.")


async def remove_friend(session: AsyncSession, user_id: UUID, friend_user_id: UUID) -> None:
    """Удалить дружбу в обе стороны."""
    result = await session.execute(
        delete(Friendship).where(
            Friendship.status == "accepted",
            (
                ((Friendship.user_id == user_id) & (Friendship.friend_user_id == friend_user_id))
                | ((Friendship.user_id == friend_user_id) & (Friendship.friend_user_id == user_id))
            ),
        )
    )

    if result.rowcount == 0:
        raise FriendNotFound("Дружба не найдена.")


async def list_friends(session: AsyncSession, user_id: UUID) -> list[FriendRead]:
    """Друзья подтверждённые, где активная сторона — этот пользователь."""
    rows = (
        await session.execute(
            select(Friendship, User.nickname, User.avatar_url)
            .join(User, User.id == Friendship.friend_user_id)
            .options(lazyload("*"))
            .where(Friendship.user_id == user_id, Friendship.status == "accepted")
            .order_by(Friendship.created_at)
        )
    ).all()

    return [
        FriendRead(
            user_id=friend.friend_user_id,
            nickname=nickname,
            avatar_url=avatar_url,
            status=friend.status,
            since=friend.created_at,
        )
        for friend, nickname, avatar_url in rows
    ]


async def list_incoming_requests(session: AsyncSession, user_id: UUID) -> list[FriendRequestRead]:
    """Входящие неоткрытые заявки."""
    sender = aliased(User)
    recipient = aliased(User)

    rows = (
        await session.execute(
            select(Friendship, sender.nickname, sender.avatar_url, recipient.nickname)
            .join(sender, sender.id == Friendship.user_id)
            .join(recipient, recipient.id == Friendship.friend_user_id)
            .options(lazyload("*"))
            .where(
                Friendship.friend_user_id == user_id,
                Friendship.status == "pending",
            )
            .order_by(Friendship.created_at)
        )
    ).all()

    return [
        FriendRequestRead(
            from_user_id=link.user_id,
            from_nickname=from_nickname,
            from_avatar_url=from_avatar_url,
            to_user_id=link.friend_user_id,
            to_nickname=to_nickname,
            status=link.status,
            created_at=link.created_at,
        )
        for link, from_nickname, from_avatar_url, to_nickname in rows
    ]


async def list_outgoing_requests(session: AsyncSession, user_id: UUID) -> list[FriendRequestRead]:
    """Исходящие неоткрытые заявки."""
    sender = aliased(User)
    recipient = aliased(User)

    rows = (
        await session.execute(
            select(Friendship, sender.nickname, sender.avatar_url, recipient.nickname)
            .join(sender, sender.id == Friendship.user_id)
            .join(recipient, recipient.id == Friendship.friend_user_id)
            .options(lazyload("*"))
            .where(Friendship.user_id == user_id, Friendship.status == "pending")
            .order_by(Friendship.created_at)
        )
    ).all()

    return [
        FriendRequestRead(
            from_user_id=link.user_id,
            from_nickname=from_nickname,
            from_avatar_url=from_avatar_url,
            to_user_id=link.friend_user_id,
            to_nickname=to_nickname,
            status=link.status,
            created_at=link.created_at,
        )
        for link, from_nickname, from_avatar_url, to_nickname in rows
    ]


async def search_users(
    session: AsyncSession,
    query: str,
    exclude_user_id: UUID,
    *,
    limit: int = 10,
) -> list[User]:
    """Найти активных пользователей по никнейму, чтобы отправить заявку.

    Возвращаются только публичные поля профиля. Сам ищущий исключён; пустой
    запрос не выполняется, чтобы не отдавать весь список пользователей.
    """

    text = query.strip()

    if not text:
        return []

    rows = (
        await session.execute(
            select(User)
            .options(lazyload("*"))
            .where(
                User.is_active.is_(True),
                User.id != exclude_user_id,
                User.nickname.ilike(f"%{text}%"),
            )
            .order_by(User.nickname)
            .limit(limit)
        )
    ).scalars().all()

    return list(rows)
