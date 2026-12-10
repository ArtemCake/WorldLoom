# backend/app/modules/users/friends_api.py

"""HTTP API друзей и заявок в друзья.

Список друзей и заявки видны только участникам связи: чужие связи не
различаются с отсутствующими (404). Записи требуют CSRF и входа.
"""

from __future__ import annotations

from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Query, Response
from sqlalchemy.ext.asyncio import AsyncSession

from backend.app.infrastructure.database.session import get_async_session
from backend.app.modules.auth.dependencies import get_current_user
from backend.app.modules.users.errors import (
    FriendConflict,
    FriendError,
    FriendNotFound,
    SelfFriendForbidden,
)
from backend.app.modules.users.models.user import User
from backend.app.modules.users.schemas.friends import (
    FriendCandidateRead,
    FriendRead,
    FriendRequestCreate,
    FriendRequestRead,
)
from backend.app.modules.users.services.friends import (
    accept_friendship,
    cancel_friend_request,
    decline_friend_request,
    list_friends,
    list_incoming_requests,
    list_outgoing_requests,
    remove_friend,
    request_friendship,
    search_users,
)
from backend.app.web.csrf import enforce_csrf


SessionDependency = Annotated[AsyncSession, Depends(get_async_session)]
CurrentUser = Annotated[User, Depends(get_current_user)]


router = APIRouter(prefix="/friends", tags=["friends"])


def _http_error(status_code: int, detail: str) -> Exception:
    from fastapi import HTTPException

    return HTTPException(status_code=status_code, detail=detail, headers={"Cache-Control": "no-store"})


class FriendsOperation:
    """Транзакция друзей: коммит только успех, ошибки — в HTTP-коды."""

    def __init__(self, session: AsyncSession, *, write: bool = False) -> None:
        self._session = session
        self._write = write

    async def __aenter__(self) -> "FriendsOperation":
        return self

    async def __aexit__(self, exc_type, exc, tb) -> bool:
        session = self._session

        if exc_type is None:
            if self._write:
                await session.commit()
            else:
                await session.rollback()
            return False

        await session.rollback()

        if isinstance(exc, FriendNotFound):
            raise _http_error(404, exc.message) from None
        if isinstance(exc, (FriendConflict, SelfFriendForbidden)):
            raise _http_error(409, exc.message) from None
        if isinstance(exc, FriendError):
            raise _http_error(400, exc.message) from None

        return False


router_operation = FriendsOperation


@router.get("/list", response_model=list[FriendRead], operation_id="listFriends")
async def list_friends_endpoint(
    response: Response,
    session: SessionDependency,
    current_user: CurrentUser,
) -> list[FriendRead]:
    response.headers["Cache-Control"] = "no-store"

    async with FriendsOperation(session):
        return await list_friends(session, current_user.id)


@router.get(
    "/search",
    response_model=list[FriendCandidateRead],
    operation_id="searchFriendCandidates",
)
async def search_candidates_endpoint(
    response: Response,
    session: SessionDependency,
    current_user: CurrentUser,
    q: str = Query(default="", max_length=100),
) -> list[FriendCandidateRead]:
    """Найти пользователей по никнейму, чтобы отправить заявку в друзья."""

    response.headers["Cache-Control"] = "no-store"

    async with FriendsOperation(session):
        users = await search_users(session, q, current_user.id)
        return [
            FriendCandidateRead(
                user_id=user.id,
                nickname=user.nickname,
                avatar_url=user.avatar_url,
            )
            for user in users
        ]


@router.get(
    "/requests/incoming",
    response_model=list[FriendRequestRead],
    operation_id="listIncomingFriendRequests",
)
async def list_incoming_endpoint(
    response: Response,
    session: SessionDependency,
    current_user: CurrentUser,
) -> list[FriendRequestRead]:
    response.headers["Cache-Control"] = "no-store"

    async with FriendsOperation(session):
        return await list_incoming_requests(session, current_user.id)


@router.get(
    "/requests/outgoing",
    response_model=list[FriendRequestRead],
    operation_id="listOutgoingFriendRequests",
)
async def list_outgoing_endpoint(
    response: Response,
    session: SessionDependency,
    current_user: CurrentUser,
) -> list[FriendRequestRead]:
    response.headers["Cache-Control"] = "no-store"

    async with FriendsOperation(session):
        return await list_outgoing_requests(session, current_user.id)


@router.post(
    "/requests",
    response_model=FriendRequestRead,
    status_code=201,
    operation_id="createFriendRequest",
    dependencies=[Depends(enforce_csrf)],
)
async def create_request_endpoint(
    data: FriendRequestCreate,
    response: Response,
    session: SessionDependency,
    current_user: CurrentUser,
) -> FriendRequestRead:
    response.headers["Cache-Control"] = "no-store"

    async with FriendsOperation(session, write=True):
        link = await request_friendship(session, current_user.id, data.friend_user_id)

        return FriendRequestRead(
            from_user_id=link.user_id,
            from_nickname=current_user.nickname,
            from_avatar_url=current_user.avatar_url,
            to_user_id=link.friend_user_id,
            to_nickname="",
            status=link.status,
            created_at=link.created_at,
        )


@router.post(
    "/requests/{from_user_id}/accept",
    response_model=FriendRead,
    operation_id="acceptFriendRequest",
    dependencies=[Depends(enforce_csrf)],
)
async def accept_request_endpoint(
    from_user_id: UUID,
    response: Response,
    session: SessionDependency,
    current_user: CurrentUser,
) -> FriendRead:
    response.headers["Cache-Control"] = "no-store"

    async with FriendsOperation(session, write=True):
        link = await accept_friendship(session, current_user.id, from_user_id)
        friends = await list_friends(session, current_user.id)

        for friend in friends:
            if friend.user_id == link.user_id:
                return friend

        raise _http_error(404, "Друг не найден.")


@router.delete(
    "/requests/{from_user_id}",
    status_code=204,
    operation_id="declineFriendRequest",
    dependencies=[Depends(enforce_csrf)],
)
async def decline_request_endpoint(
    from_user_id: UUID,
    response: Response,
    session: SessionDependency,
    current_user: CurrentUser,
) -> Response:
    """Отклонить входящую заявку или отозвать исходящую."""
    response.headers["Cache-Control"] = "no-store"

    async with FriendsOperation(session, write=True):
        try:
            await decline_friend_request(session, current_user.id, from_user_id)
        except FriendNotFound:
            await cancel_friend_request(session, current_user.id, from_user_id)

    return Response(status_code=204, headers={"Cache-Control": "no-store"})


@router.delete(
    "/{friend_user_id}",
    status_code=204,
    operation_id="removeFriend",
    dependencies=[Depends(enforce_csrf)],
)
async def remove_friend_endpoint(
    friend_user_id: UUID,
    response: Response,
    session: SessionDependency,
    current_user: CurrentUser,
) -> Response:
    response.headers["Cache-Control"] = "no-store"

    async with FriendsOperation(session, write=True):
        await remove_friend(session, current_user.id, friend_user_id)

    return Response(status_code=204, headers={"Cache-Control": "no-store"})
