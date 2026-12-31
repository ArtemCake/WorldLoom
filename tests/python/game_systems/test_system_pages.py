# tests/python/game_systems/test_system_pages.py

"""HTML-страницы каталога и книги правил: право экспорта в контексте.

Кнопка «Экспорт JSON» видима только при серверном праве export, поэтому
проверяется, что ``can_export`` попадает в контекст рендера: для владельца —
истина, для зрителя публичной системы — ложь, для списка и анонима — ложь
без обращения к доступам.
"""

from __future__ import annotations

import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, patch
from uuid import uuid4

from fastapi import FastAPI
from fastapi_csrf_protect import CsrfProtect
from httpx import ASGITransport, AsyncClient
from starlette.responses import HTMLResponse

from backend.app.infrastructure.database.session import get_async_session
from backend.app.modules.auth.dependencies import get_optional_user
from backend.app.modules.game_systems import pages
from backend.app.modules.game_systems.errors import GameSystemNotFound
from backend.app.modules.game_systems.services import access_service


def access_with(role: str | None, scope: str = "public") -> access_service.SystemAccess:
	"""Настоящий SystemAccess с фиктивной системой для проверки allows()."""
	return access_service.SystemAccess(
		system=SimpleNamespace(visibility_scope=scope),
		role=role,
		manages_content=False,
	)


class SystemPageTests(unittest.IsolatedAsyncioTestCase):
	async def asyncSetUp(self):
		self.app = FastAPI()
		self.app.include_router(pages.router)

		async def anonymous():
			return None

		async def csrf_dependency():
			return None

		async def fake_session():
			return SimpleNamespace()

		self.app.dependency_overrides[get_optional_user] = anonymous
		self.app.dependency_overrides[CsrfProtect] = csrf_dependency
		self.app.dependency_overrides[get_async_session] = fake_session

		self.client = AsyncClient(transport=ASGITransport(app=self.app), base_url="http://test")
		self.addAsyncCleanup(self.client.aclose)

	def render(self):
		return Mock(return_value=HTMLResponse("<main></main>"))

	async def test_view_page_renders_book_template(self):
		renderer = self.render()

		with patch.object(pages, "render_page", renderer):
			response = await self.client.get(f"/game-systems/catalog/{uuid4()}")

		self.assertEqual(response.status_code, 200, response.text)
		self.assertEqual(renderer.call_args.args[1], "game_systems/book.html")

	async def test_anonymous_visitor_gets_no_export(self):
		renderer = self.render()
		access = AsyncMock()

		with patch.object(pages, "render_page", renderer), patch.object(access_service, "get_access", access):
			response = await self.client.get(f"/game-systems/catalog/{uuid4()}")

		self.assertEqual(response.status_code, 200, response.text)
		self.assertIs(renderer.call_args.args[2]["can_export"], False)
		access.assert_not_awaited()

	async def test_owner_sees_export_flag(self):
		actor = SimpleNamespace(id="owner-1")

		async def logged_in():
			return actor

		self.app.dependency_overrides[get_optional_user] = logged_in
		renderer = self.render()
		access = AsyncMock(return_value=access_with(access_service.ROLE_OWNER))

		with patch.object(pages, "render_page", renderer), patch.object(access_service, "get_access", access):
			response = await self.client.get(f"/game-systems/catalog/{uuid4()}")

		self.assertEqual(response.status_code, 200, response.text)
		self.assertIs(renderer.call_args.args[2]["can_export"], True)
		# Проверка повторяет эндпоинт экспорта: снятая с публикации система выгружается.
		self.assertIs(access.await_args.kwargs["active_only"], False)

	async def test_public_viewer_gets_no_export(self):
		actor = SimpleNamespace(id="viewer-1")

		async def logged_in():
			return actor

		self.app.dependency_overrides[get_optional_user] = logged_in
		renderer = self.render()
		access = AsyncMock(return_value=access_with(None, scope=access_service.PUBLIC_SCOPE))

		with patch.object(pages, "render_page", renderer), patch.object(access_service, "get_access", access):
			response = await self.client.get(f"/game-systems/catalog/{uuid4()}")

		self.assertEqual(response.status_code, 200, response.text)
		self.assertIs(renderer.call_args.args[2]["can_export"], False)

	async def test_missing_system_gets_no_export(self):
		actor = SimpleNamespace(id="owner-1")

		async def logged_in():
			return actor

		self.app.dependency_overrides[get_optional_user] = logged_in
		renderer = self.render()
		access = AsyncMock(side_effect=GameSystemNotFound("Игровая система не найдена"))

		with patch.object(pages, "render_page", renderer), patch.object(access_service, "get_access", access):
			response = await self.client.get(f"/game-systems/catalog/{uuid4()}")

		self.assertEqual(response.status_code, 200, response.text)
		self.assertIs(renderer.call_args.args[2]["can_export"], False)

	async def test_list_page_skips_access_check(self):
		renderer = self.render()
		access = AsyncMock()

		with patch.object(pages, "render_page", renderer), patch.object(access_service, "get_access", access):
			response = await self.client.get("/game-systems/catalog")

		self.assertEqual(response.status_code, 200, response.text)
		self.assertEqual(renderer.call_args.args[1], "game_systems/catalog.html")
		self.assertIs(renderer.call_args.args[2]["can_export"], False)
		access.assert_not_awaited()