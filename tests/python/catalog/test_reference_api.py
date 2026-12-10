# tests/python/catalog/test_reference_api.py

"""HTTP-граница CRUD справочных данных.

Проверяют без PostgreSQL: аноним получает 401 на запись, авторизованный —
201/200; чужая приватная запись неотличима от отсутствующей (404);
заголовок Cache-Control запрещает кеширование.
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
from backend.app.modules.catalog import reference_api
from backend.app.modules.catalog.errors import CatalogNotFound
from backend.app.web.csrf import enforce_csrf


class FakeSession:
    """Сессия-заглушка: операции каталога только читают и откатывают."""

    def __init__(self):
        self.new = set()
        self.dirty = set()
        self.deleted = set()
        self.commit = AsyncMock()
        self.rollback = AsyncMock()


def race_row(**overrides):
    values = dict(
        id=uuid4(),
        system_id=uuid4(),
        owner_id=uuid4(),
        name="Эльф",
        slug="elf",
        description=None,
        size_id=None,
        speed=30,
        ability_bonuses={"dex": 2},
        proficiencies=None,
        is_homebrew=False,
        visibility_scope="private",
    )
    values.update(overrides)
    return SimpleNamespace(**values)


class ReferenceApiTests(unittest.IsolatedAsyncioTestCase):
    """GET/POST/PATCH/DELETE справочных данных."""

    async def build_client(self, *, user=None, authenticated=True):
        self.session = FakeSession()
        app = FastAPI()
        app.include_router(reference_api.router)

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

    async def test_list_races_returns_rows(self):
        user = self.actor()
        client = await self.build_client(user=user)
        row = race_row(owner_id=user.id, visibility_scope="public")
        mock = AsyncMock(return_value=[row])

        with patch.object(reference_api, "list_races", mock):
            response = await client.get(f"/game-systems/{row.system_id}/reference/races")

        self.assertEqual(response.status_code, 200, response.text)
        body = response.json()
        self.assertEqual([item["id"] for item in body], [str(row.id)])
        self.assertEqual(response.headers["cache-control"], "no-store")
        self.assertEqual(mock.await_args.args[2], user.id)

    async def test_get_private_foreign_race_is_not_found(self):
        user = self.actor()
        client = await self.build_client(user=user)
        mock = AsyncMock(side_effect=CatalogNotFound("Раса не найдена."))

        with patch.object(reference_api, "get_race", mock):
            response = await client.get(
                f"/game-systems/{uuid4()}/reference/races/{uuid4()}"
            )

        self.assertEqual(response.status_code, 404)

    async def test_list_classes_and_spells(self):
        user = self.actor()
        client = await self.build_client(user=user)

        with patch.object(reference_api, "list_character_classes", AsyncMock(return_value=[])):
            response = await client.get(f"/game-systems/{uuid4()}/reference/classes")
        self.assertEqual(response.status_code, 200, response.text)

        with patch.object(reference_api, "list_spells", AsyncMock(return_value=[])):
            response = await client.get(f"/game-systems/{uuid4()}/reference/spells")
        self.assertEqual(response.status_code, 200, response.text)

        with patch.object(reference_api, "list_subclasses", AsyncMock(return_value=[])):
            response = await client.get(f"/game-systems/{uuid4()}/reference/subclasses")
        self.assertEqual(response.status_code, 200, response.text)

    # ---------- запись ----------

    async def test_create_race_returns_201(self):
        user = self.actor()
        client = await self.build_client(user=user)
        system_id = uuid4()
        row = race_row(system_id=system_id, owner_id=user.id)
        mock = AsyncMock(return_value=row)

        with patch.object(reference_api, "create_race", mock):
            response = await client.post(
                f"/game-systems/{system_id}/reference/races",
                json={"name": "Эльф", "slug": "elf"},
            )

        self.assertEqual(response.status_code, 201, response.text)
        self.assertEqual(response.json()["slug"], "elf")
        self.assertEqual(mock.await_args.args[2], user.id)
        self.session.commit.assert_awaited_once()

    async def test_update_foreign_race_returns_404(self):
        user = self.actor()
        client = await self.build_client(user=user)
        mock = AsyncMock(side_effect=CatalogNotFound("Раса не найдена."))

        with patch.object(reference_api, "update_race", mock):
            response = await client.patch(
                f"/game-systems/{uuid4()}/reference/races/{uuid4()}",
                json={"name": "Новое"},
            )

        self.assertEqual(response.status_code, 404)
        self.session.rollback.assert_awaited_once()

    async def test_delete_race_returns_204(self):
        user = self.actor()
        client = await self.build_client(user=user)
        mock = AsyncMock()

        with patch.object(reference_api, "delete_race", mock):
            response = await client.delete(
                f"/game-systems/{uuid4()}/reference/races/{uuid4()}"
            )

        self.assertEqual(response.status_code, 204, response.text)
        self.session.commit.assert_awaited_once()

    async def test_create_spell_requires_login(self):
        """Без входа запись закрыта: 401, сервис не вызван."""
        self.session = FakeSession()
        app = FastAPI()
        app.include_router(reference_api.router)

        async def session_dependency():
            yield self.session

        app.dependency_overrides[get_async_session] = session_dependency

        async def csrf_dependency():
            return None

        app.dependency_overrides[enforce_csrf] = csrf_dependency

        client = AsyncClient(transport=ASGITransport(app=app), base_url="http://test")
        self.addAsyncCleanup(client.aclose)

        response = await client.post(
            f"/game-systems/{uuid4()}/reference/spells",
            json={
                "name": "Огненный шар",
                "slug": "fireball",
                "casting_time": "1 действие",
                "range": "150 футов",
                "duration": "Мгновенно",
            },
        )
        self.assertEqual(response.status_code, 401, response.text)

    async def test_anonymous_read_requires_login(self):
        """Справочные данные закрыты для анонима: без входа 401."""
        self.session = FakeSession()
        app = FastAPI()
        app.include_router(reference_api.router)

        async def session_dependency():
            yield self.session

        app.dependency_overrides[get_async_session] = session_dependency

        client = AsyncClient(transport=ASGITransport(app=app), base_url="http://test")
        self.addAsyncCleanup(client.aclose)

        response = await client.get(f"/game-systems/{uuid4()}/reference/races")
        self.assertEqual(response.status_code, 401, response.text)


if __name__ == "__main__":
    unittest.main()
