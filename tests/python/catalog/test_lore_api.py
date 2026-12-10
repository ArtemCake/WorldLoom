# tests/python/catalog/test_lore_api.py

"""HTTP-граница лора без PostgreSQL: авторизация, коды ошибок, кеш."""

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
from backend.app.modules.catalog import lore_api
from backend.app.modules.catalog.errors import CatalogConflict, CatalogNotFound
from backend.app.web.csrf import enforce_csrf


class FakeSession:
	def __init__(self):
		self.commit = AsyncMock()
		self.rollback = AsyncMock()


def lore_row(**overrides):
	values = dict(
		id=uuid4(),
		system_id=uuid4(),
		owner_id=uuid4(),
		title="Река Аиста",
		slug="river-a",
		content="Текст",
		entry_type="location",
		parent_entry_id=None,
		tags_json=None,
		is_homebrew=False,
		visibility_scope="private",
		created_at=datetime.now(timezone.utc),
		updated_at=datetime.now(timezone.utc),
	)
	values.update(overrides)
	return SimpleNamespace(**values)


class LoreApiTests(unittest.IsolatedAsyncioTestCase):
	async def build_client(self, *, user=None, authenticated=True):
		self.session = FakeSession()
		app = FastAPI()
		app.include_router(lore_api.router)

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

	async def test_anonymous_read_requires_login(self):
		client = await self.build_client(authenticated=False)
		response = await client.get(f"/game-systems/{uuid4()}/lore")
		self.assertEqual(response.status_code, 401, response.text)

	async def test_list_returns_rows(self):
		user = self.actor()
		client = await self.build_client(user=user)
		row = lore_row(owner_id=user.id)

		with patch.object(lore_api, "get_system_or_404", AsyncMock(return_value=row)), \
				patch.object(lore_api, "list_lore_entries", AsyncMock(return_value=[row])):
			response = await client.get(f"/game-systems/{row.system_id}/lore")

		self.assertEqual(response.status_code, 200, response.text)
		self.assertEqual(response.json()[0]["slug"], "river-a")
		self.assertEqual(response.headers["cache-control"], "no-store")

	async def test_unknown_system_returns_404(self):
		user = self.actor()
		client = await self.build_client(user=user)

		with patch.object(lore_api, "get_system_or_404", AsyncMock(side_effect=CatalogNotFound("Игровая система не найдена."))):
			response = await client.get(f"/game-systems/{uuid4()}/lore")

		self.assertEqual(response.status_code, 404, response.text)

	async def test_create_returns_201(self):
		user = self.actor()
		client = await self.build_client(user=user)
		row = lore_row(owner_id=user.id)
		mock = AsyncMock(return_value=row)

		with patch.object(lore_api, "get_system_or_404", AsyncMock(return_value=row)), \
				patch.object(lore_api, "create_lore_entry", mock):
			response = await client.post(
				f"/game-systems/{row.system_id}/lore",
				json={"title": "Река Аиста", "slug": "river-a", "content": "Текст", "entry_type": "location"},
			)

		self.assertEqual(response.status_code, 201, response.text)
		self.session.commit.assert_awaited_once()

	async def test_duplicate_slug_returns_409(self):
		user = self.actor()
		client = await self.build_client(user=user)
		row = lore_row(owner_id=user.id)

		with patch.object(lore_api, "get_system_or_404", AsyncMock(return_value=row)), \
				patch.object(lore_api, "create_lore_entry", AsyncMock(side_effect=CatalogConflict("Статья лора с таким slug уже существует."))):
			response = await client.post(
				f"/game-systems/{row.system_id}/lore",
				json={"title": "Другая", "slug": "river-a", "content": "Текст", "entry_type": "location"},
			)

		self.assertEqual(response.status_code, 409, response.text)

	async def test_delete_returns_204(self):
		user = self.actor()
		client = await self.build_client(user=user)
		row = lore_row(owner_id=user.id)

		with patch.object(lore_api, "get_system_or_404", AsyncMock(return_value=row)), \
				patch.object(lore_api, "delete_lore_entry", AsyncMock()):
			response = await client.delete(f"/game-systems/{row.system_id}/lore/{uuid4()}")

		self.assertEqual(response.status_code, 204, response.text)

	async def test_update_foreign_returns_404(self):
		user = self.actor()
		client = await self.build_client(user=user)
		row = lore_row(owner_id=user.id)

		with patch.object(lore_api, "get_system_or_404", AsyncMock(return_value=row)), \
				patch.object(lore_api, "update_lore_entry", AsyncMock(side_effect=CatalogNotFound("Статья лора не найдена."))):
			response = await client.patch(
				f"/game-systems/{row.system_id}/lore/{uuid4()}",
				json={"title": "Новое"},
			)

		self.assertEqual(response.status_code, 404, response.text)


if __name__ == "__main__":
	unittest.main()
