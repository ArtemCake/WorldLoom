# tests/python/catalog/test_reference_extra_api.py

"""HTTP-граница единого CRUD «остальных» справочников.

Проверяют без PostgreSQL: неизвестный вид справочника отсекается до БД, запись
требует входа, ответы запрещают кеширование, а тело запроса валидируется схемой
вида (лишние поля и неверные значения дают 422).
"""

from __future__ import annotations

import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch
from uuid import uuid4

from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient

from backend.app.infrastructure.database.session import get_async_session
from backend.app.modules.auth.dependencies import get_current_user
from backend.app.modules.catalog import reference_extra_api
from backend.app.web.csrf import enforce_csrf


class FakeSession:
    """Сессия-заглушка: сервис подменён, транзакция только откатывается."""

    def __init__(self):
        self.new = set()
        self.dirty = set()
        self.deleted = set()
        self.commit = AsyncMock()
        self.rollback = AsyncMock()


def language_row(**overrides):
    values = dict(
        id=uuid4(),
        system_id=uuid4(),
        owner_id=uuid4(),
        name="Эльфийский",
        slug="elvish",
        description=None,
        script="Эльфийская вязь",
        is_standard=True,
        is_secret=False,
        is_homebrew=False,
        visibility_scope="private",
        is_active=True,
    )
    values.update(overrides)
    return SimpleNamespace(**values)


class ReferenceExtraApiTests(unittest.IsolatedAsyncioTestCase):
    async def build_client(self, *, user=None, authenticated=True):
        self.session = FakeSession()
        app = FastAPI()
        app.include_router(reference_extra_api.router)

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
        return SimpleNamespace(id=uuid4(), roles=[], admin_permissions=[])

    # ---------- чтение ----------

    async def test_list_requires_login(self):
        client = await self.build_client(authenticated=False)
        response = await client.get(f"/game-systems/{uuid4()}/reference/languages")

        self.assertEqual(response.status_code, 401, response.text)

    async def test_list_returns_rows_and_no_store(self):
        user = self.actor()
        client = await self.build_client(user=user)
        row = language_row()

        with patch.object(reference_extra_api, "list_items", AsyncMock(return_value=[row])):
            response = await client.get(f"/game-systems/{row.system_id}/reference/languages")

        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.json()[0]["slug"], "elvish")
        self.assertEqual(response.headers["cache-control"], "no-store")

    async def test_unknown_kind_is_rejected(self):
        client = await self.build_client(user=self.actor())
        response = await client.get(f"/game-systems/{uuid4()}/reference/widgets")

        self.assertEqual(response.status_code, 422, response.text)

    async def test_get_returns_row(self):
        user = self.actor()
        client = await self.build_client(user=user)
        row = language_row()

        with patch.object(reference_extra_api, "get_item", AsyncMock(return_value=row)):
            response = await client.get(
                f"/game-systems/{row.system_id}/reference/languages/{row.id}"
            )

        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.json()["id"], str(row.id))

    # ---------- запись ----------

    async def test_create_validates_payload(self):
        user = self.actor()
        client = await self.build_client(user=user)
        row = language_row()

        with patch.object(reference_extra_api, "create_item", AsyncMock(return_value=row)) as create:
            response = await client.post(
                f"/game-systems/{row.system_id}/reference/languages",
                json={"name": "Гномий", "slug": "dwarvish", "visibility_scope": "public"},
            )

        self.assertEqual(response.status_code, 201, response.text)
        create.assert_awaited_once()
        payload = create.await_args.args[-1]
        self.assertEqual(payload.slug, "dwarvish")
        self.assertEqual(payload.visibility_scope, "public")

    async def test_create_rejects_unknown_field(self):
        user = self.actor()
        client = await self.build_client(user=user)

        response = await client.post(
            f"/game-systems/{uuid4()}/reference/languages",
            json={"name": "Гномий", "slug": "dwarvish", "unexpected": True},
        )

        self.assertEqual(response.status_code, 422, response.text)

    async def test_create_rejects_bad_slug(self):
        user = self.actor()
        client = await self.build_client(user=user)

        response = await client.post(
            f"/game-systems/{uuid4()}/reference/languages",
            json={"name": "Гномий", "slug": "Неверный Код"},
        )

        self.assertEqual(response.status_code, 422, response.text)

    async def test_update_returns_row(self):
        user = self.actor()
        client = await self.build_client(user=user)
        row = language_row(name="Обновлённый")

        with patch.object(reference_extra_api, "update_item", AsyncMock(return_value=row)) as update:
            response = await client.patch(
                f"/game-systems/{row.system_id}/reference/languages/{row.id}",
                json={"name": "Обновлённый"},
            )

        self.assertEqual(response.status_code, 200, response.text)
        update.assert_awaited_once()

    async def test_delete_returns_204(self):
        user = self.actor()
        client = await self.build_client(user=user)

        with patch.object(reference_extra_api, "delete_item", AsyncMock(return_value=None)):
            response = await client.delete(
                f"/game-systems/{uuid4()}/reference/languages/{uuid4()}"
            )

        self.assertEqual(response.status_code, 204, response.text)
        self.assertEqual(response.headers["cache-control"], "no-store")
