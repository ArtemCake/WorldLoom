# tests/python/users/test_friends_api.py

"""HTTP-граница друзей без PostgreSQL.

Проверяют: без входа — 401; заявка — 201; дубль — 409; удаление — 204;
чужая заявка — 404.
"""

from __future__ import annotations

import unittest
from datetime import datetime, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch
from uuid import uuid4

from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient

from backend.app.infrastructure.database.session import get_async_session
from backend.app.modules.auth.dependencies import get_current_user
from backend.app.modules.users import friends_api
from backend.app.modules.users.errors import FriendConflict, FriendNotFound, SelfFriendForbidden
from backend.app.web.csrf import enforce_csrf


class FakeSession:
    def __init__(self):
        self.commit = AsyncMock()
        self.rollback = AsyncMock()


def friend_row(user_id=None):
    return SimpleNamespace(
        user_id=user_id or uuid4(),
        nickname="bob",
        avatar_url=None,
        status="accepted",
        since=datetime.now(timezone.utc),
    )


class FriendsApiTests(unittest.IsolatedAsyncioTestCase):
    async def build_client(self, *, user=None, authenticated=True):
        self.session = FakeSession()
        app = FastAPI()
        app.include_router(friends_api.router)

        async def session_dependency():
            yield self.session

        app.dependency_overrides[get_async_session] = session_dependency

        if authenticated and user is not None:
            async def user_dependency():
                return user

            app.dependency_overrides[get_current_user] = user_dependency

        async def csrf_dependency():
            return None

        app.dependency_overrides[enforce_csrf] = csrf_dependency

        client = AsyncClient(transport=ASGITransport(app=app), base_url="http://test")
        self.addAsyncCleanup(client.aclose)
        return client

    def actor(self):
        return SimpleNamespace(id=uuid4(), nickname="alice", avatar_url=None)

    # ---------- чтение ----------

    async def test_list_requires_login(self):
        client = await self.build_client(authenticated=False)
        response = await client.get("/friends/list")
        self.assertEqual(response.status_code, 401, response.text)

    async def test_list_friends_returns_rows(self):
        user = self.actor()
        client = await self.build_client(user=user)
        row = friend_row()
        mock = AsyncMock(return_value=[row])

        with patch.object(friends_api, "list_friends", mock):
            response = await client.get("/friends/list")

        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.json()[0]["user_id"], str(row.user_id))
        self.assertEqual(response.headers["cache-control"], "no-store")

    async def test_search_candidates_requires_login(self):
        client = await self.build_client(authenticated=False)
        response = await client.get("/friends/search?q=bob")
        self.assertEqual(response.status_code, 401, response.text)

    async def test_search_candidates_returns_public_fields(self):
        user = self.actor()
        client = await self.build_client(user=user)
        candidate = SimpleNamespace(id=uuid4(), nickname="bobby", avatar_url=None)

        with patch.object(friends_api, "search_users", AsyncMock(return_value=[candidate])):
            response = await client.get("/friends/search?q=bob")

        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.json()[0]["nickname"], "bobby")
        self.assertEqual(response.json()[0]["user_id"], str(candidate.id))

    async def test_incoming_requests(self):
        user = self.actor()
        client = await self.build_client(user=user)

        with patch.object(friends_api, "list_incoming_requests", AsyncMock(return_value=[])):
            response = await client.get("/friends/requests/incoming")

        self.assertEqual(response.status_code, 200, response.text)

    # ---------- запись ----------

    async def test_create_request_returns_201(self):
        user = self.actor()
        client = await self.build_client(user=user)
        target = uuid4()
        link = SimpleNamespace(
            user_id=user.id,
            friend_user_id=target,
            status="pending",
            created_at=datetime.now(timezone.utc),
        )
        mock = AsyncMock(return_value=link)

        with patch.object(friends_api, "request_friendship", mock):
            response = await client.post(
                "/friends/requests",
                json={"friend_user_id": str(target)},
            )

        self.assertEqual(response.status_code, 201, response.text)
        self.session.commit.assert_awaited_once()

    async def test_duplicate_request_returns_409(self):
        user = self.actor()
        client = await self.build_client(user=user)
        mock = AsyncMock(side_effect=FriendConflict())

        with patch.object(friends_api, "request_friendship", mock):
            response = await client.post(
                "/friends/requests",
                json={"friend_user_id": str(uuid4())},
            )

        self.assertEqual(response.status_code, 409, response.text)
        self.session.rollback.assert_awaited_once()

    async def test_self_request_returns_409(self):
        user = self.actor()
        client = await self.build_client(user=user)
        mock = AsyncMock(side_effect=SelfFriendForbidden())

        with patch.object(friends_api, "request_friendship", mock):
            response = await client.post(
                "/friends/requests",
                json={"friend_user_id": str(user.id)},
            )

        self.assertEqual(response.status_code, 409, response.text)

    async def test_accept_unknown_returns_404(self):
        user = self.actor()
        client = await self.build_client(user=user)
        mock = AsyncMock(side_effect=FriendNotFound())

        with patch.object(friends_api, "accept_friendship", mock):
            response = await client.post(f"/friends/requests/{uuid4()}/accept")

        self.assertEqual(response.status_code, 404, response.text)

    async def test_remove_friend_returns_204(self):
        user = self.actor()
        client = await self.build_client(user=user)

        with patch.object(friends_api, "remove_friend", AsyncMock()):
            response = await client.delete(f"/friends/{uuid4()}")

        self.assertEqual(response.status_code, 204, response.text)
        self.session.commit.assert_awaited_once()

    async def test_decline_returns_204(self):
        user = self.actor()
        client = await self.build_client(user=user)

        with patch.object(friends_api, "decline_friend_request", AsyncMock()):
            response = await client.delete(f"/friends/requests/{uuid4()}")

        self.assertEqual(response.status_code, 204, response.text)


if __name__ == "__main__":
    unittest.main()
