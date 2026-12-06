# tests/python/catalog/test_anonymous_catalog.py

"""ПР-02, ПР-49: публичное доступно без входа, закрытое не выдаётся.

Требование ТЗ (§2): публичные карточки каталога читаются без входа, а
закрытые не выдаются в том числе прямым запросом.

HTTP-граница проверяется без PostgreSQL: сервисы подменены, поэтому
видно, какие права эндпоинт передаёт фильтру видимости. Анонимному
зрителю передаётся ``viewer_id=None`` — ``visible_condition(None)``
оставляет только ``public``. Для анонима закрытая карточка неотличима
от отсутствующей (404), а запись невозможна (401).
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
from backend.app.modules.auth.dependencies import get_current_user, get_optional_user
from backend.app.modules.catalog import api as catalog_api
from backend.app.modules.catalog import service as catalog_service
from backend.app.modules.catalog.errors import CatalogNotFound
from backend.app.modules.worlds import api as worlds_api
from backend.app.modules.worlds import service as worlds_service
from backend.app.web.csrf import enforce_csrf


class FakeSession:
	"""Сессия-заглушка: операции каталога только читают и откатывают."""

	def __init__(self):
		self.new = set()
		self.dirty = set()
		self.deleted = set()
		self.commit = AsyncMock()
		self.rollback = AsyncMock()


def game_system_row():
	return SimpleNamespace(id=uuid4(), name="Публичная система", slug="public-system", description=None)


def world_row():
	now = datetime.now(timezone.utc)
	return SimpleNamespace(
		id=uuid4(), name="Публичный мир", slug="public-world", description=None, system_id=None,
		owner_id=None, visibility_scope="public", is_active=True, created_at=now, updated_at=now,
	)


class AnonymousCatalogTests(unittest.IsolatedAsyncioTestCase):
	"""GET каталогов без токена; POST/PATCH/DELETE остаются закрытыми."""

	async def build_client(self, router, *, user=None, authenticated_dependency=False):
		self.session = FakeSession()
		app = FastAPI()
		app.include_router(router)

		async def session_dependency():
			yield self.session

		app.dependency_overrides[get_async_session] = session_dependency

		if user is not None:
			async def user_dependency():
				return user

			app.dependency_overrides[get_optional_user] = user_dependency

			if authenticated_dependency:
				app.dependency_overrides[get_current_user] = user_dependency

		# CSRF в этих проверках не предмет: важна авторизация.
		async def csrf_dependency():
			return None

		app.dependency_overrides[enforce_csrf] = csrf_dependency

		client = AsyncClient(transport=ASGITransport(app=app), base_url="http://test")
		self.addAsyncCleanup(client.aclose)
		return client

	def actor(self):
		return SimpleNamespace(id=uuid4(), roles=[], admin_permissions=[])

	# ---------- каталог игровых систем ----------

	async def test_anonymous_list_passes_no_viewer(self):
		"""Без входа к фильтру передаётся viewer_id=None → остаются только public."""
		client = await self.build_client(catalog_api.router)
		mock = AsyncMock(return_value=[])

		with patch.object(catalog_service, "list_active_systems", mock):
			response = await client.get("/game-systems")

		self.assertEqual(response.status_code, 200, response.text)
		self.assertEqual(response.json(), [])
		self.assertIsNone(mock.await_args.kwargs["viewer_id"])
		self.assertIs(mock.await_args.kwargs["can_manage"], False)
		self.assertEqual(response.headers["cache-control"], "no-store")
		self.session.rollback.assert_awaited_once()

	async def test_authenticated_list_passes_viewer(self):
		"""С входом передаётся id зрителя — прежняя видимость сохраняется."""
		actor = self.actor()
		client = await self.build_client(catalog_api.router, user=actor)
		mock = AsyncMock(return_value=[])

		with patch.object(catalog_service, "list_active_systems", mock):
			response = await client.get("/game-systems")

		self.assertEqual(response.status_code, 200, response.text)
		self.assertEqual(mock.await_args.kwargs["viewer_id"], actor.id)
		self.assertIs(mock.await_args.kwargs["can_manage"], False)

	async def test_anonymous_item_passes_no_viewer(self):
		client = await self.build_client(catalog_api.router)
		row = game_system_row()
		mock = AsyncMock(return_value=row)

		with patch.object(catalog_service, "get_game_system", mock):
			response = await client.get(f"/game-systems/items/{row.id}")

		self.assertEqual(response.status_code, 200, response.text)
		self.assertEqual(response.json()["id"], str(row.id))
		self.assertIsNone(mock.await_args.kwargs["viewer_id"])
		self.assertIs(mock.await_args.kwargs["can_manage"], False)

	async def test_anonymous_closed_item_is_not_found(self):
		"""Закрытая карточка для анонима — 404, как и для чужого зрителя."""
		client = await self.build_client(catalog_api.router)
		mock = AsyncMock(side_effect=CatalogNotFound("Игровая система не найдена."))

		with patch.object(catalog_service, "get_game_system", mock):
			response = await client.get(f"/game-systems/items/{uuid4()}")

		self.assertEqual(response.status_code, 404)
		self.assertIsNone(mock.await_args.kwargs["viewer_id"])

	async def test_anonymous_access_flags_are_false(self):
		"""Анониму не выдаётся право создавать или править системы."""
		client = await self.build_client(catalog_api.router)

		response = await client.get("/game-systems/access")

		self.assertEqual(response.status_code, 200, response.text)
		body = response.json()
		self.assertEqual(
			{key: body[key] for key in ("can_create", "can_edit", "can_toggle", "can_delete")},
			{"can_create": False, "can_edit": False, "can_toggle": False, "can_delete": False},
		)
		self.assertEqual(body["list_url"], "/game-systems")

	# ---------- каталог миров ----------

	async def test_anonymous_world_list_passes_no_viewer(self):
		client = await self.build_client(worlds_api.router)
		mock = AsyncMock(return_value=[])

		with patch.object(worlds_service, "list_worlds", mock):
			response = await client.get("/worlds")

		self.assertEqual(response.status_code, 200, response.text)
		self.assertEqual(response.json(), [])
		self.assertIsNone(mock.await_args.kwargs["viewer_id"])
		self.assertIs(mock.await_args.kwargs["can_manage"], False)

	async def test_anonymous_world_item_passes_no_viewer(self):
		client = await self.build_client(worlds_api.router)
		row = world_row()
		mock = AsyncMock(return_value=row)

		with patch.object(worlds_service, "get_world", mock):
			response = await client.get(f"/worlds/{row.id}")

		self.assertEqual(response.status_code, 200, response.text)
		self.assertEqual(response.json()["id"], str(row.id))
		self.assertIsNone(mock.await_args.kwargs["viewer_id"])

	async def test_anonymous_cannot_create_world(self):
		"""Запись мира требует входа: аноним получает 401, сервис не вызван."""
		client = await self.build_client(worlds_api.router)
		mock = AsyncMock()

		with patch.object(worlds_service, "create_world", mock):
			response = await client.post("/worlds", json={"name": "Мир", "slug": "world-1"})

		self.assertEqual(response.status_code, 401, response.text)
		mock.assert_not_awaited()

	async def test_anonymous_cannot_update_world(self):
		client = await self.build_client(worlds_api.router)
		mock = AsyncMock()

		with patch.object(worlds_service, "update_world", mock):
			response = await client.patch(f"/worlds/{uuid4()}", json={"name": "Новое имя"})

		self.assertEqual(response.status_code, 401, response.text)
		mock.assert_not_awaited()

	async def test_anonymous_cannot_archive_world(self):
		client = await self.build_client(worlds_api.router)
		mock = AsyncMock()

		with patch.object(worlds_service, "deactivate_world", mock):
			response = await client.delete(f"/worlds/{uuid4()}")

		self.assertEqual(response.status_code, 401, response.text)
		mock.assert_not_awaited()


if __name__ == "__main__":
	unittest.main()
