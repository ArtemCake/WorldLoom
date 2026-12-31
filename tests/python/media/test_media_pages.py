# tests/python/media/test_media_pages.py

"""HTML-страница «Медиа»: маршрут и выбор шаблона.

Страница отдаёт оболочку, а данные подгружает клиент через JSON-API,
поэтому проверяется контракт: путь отвечает 200, вызывается нужный шаблон,
в контекст попадают пользователь и лимит размера, ответ защищён от кеширования.
"""

from __future__ import annotations

import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch

from fastapi import FastAPI
from fastapi_csrf_protect import CsrfProtect
from httpx import ASGITransport, AsyncClient
from starlette.responses import HTMLResponse

from backend.app.modules.auth.dependencies import get_optional_user
from backend.app.modules.auth.http import get_auth_settings
from backend.app.modules.media import pages


class MediaPageTests(unittest.IsolatedAsyncioTestCase):
	async def asyncSetUp(self):
		self.app = FastAPI()
		self.app.include_router(pages.router)

		async def anonymous():
			return None

		async def csrf_dependency():
			return None

		async def settings_dependency():
			return SimpleNamespace(MEDIA_MAX_BYTES=1048576)

		self.app.dependency_overrides[get_optional_user] = anonymous
		self.app.dependency_overrides[CsrfProtect] = csrf_dependency
		self.app.dependency_overrides[get_auth_settings] = settings_dependency

		self.client = AsyncClient(transport=ASGITransport(app=self.app), base_url="http://test")
		self.addAsyncCleanup(self.client.aclose)

	async def test_page_renders_media_template(self):
		renderer = Mock(return_value=HTMLResponse("<main></main>"))

		with patch.object(pages, "render_page", renderer):
			response = await self.client.get("/media")

		self.assertEqual(response.status_code, 200, response.text)
		self.assertEqual(renderer.call_args.args[1], "media/library.html")

	async def test_anonymous_visitor_sees_page_without_user(self):
		renderer = Mock(return_value=HTMLResponse("<main></main>"))

		with patch.object(pages, "render_page", renderer):
			response = await self.client.get("/media")

		self.assertEqual(response.status_code, 200, response.text)
		self.assertIsNone(renderer.call_args.args[2]["user"])

	async def test_user_is_passed_to_context(self):
		actor = SimpleNamespace(id="user-1")

		async def logged_in():
			return actor

		self.app.dependency_overrides[get_optional_user] = logged_in

		renderer = Mock(return_value=HTMLResponse("<main></main>"))

		with patch.object(pages, "render_page", renderer):
			response = await self.client.get("/media")

		self.assertEqual(response.status_code, 200, response.text)
		self.assertIs(renderer.call_args.args[2]["user"], actor)

	async def test_media_limit_is_passed_to_context(self):
		renderer = Mock(return_value=HTMLResponse("<main></main>"))

		with patch.object(pages, "render_page", renderer):
			response = await self.client.get("/media")

		self.assertEqual(response.status_code, 200, response.text)
		self.assertEqual(renderer.call_args.args[2]["media_max_bytes"], 1048576)

	async def test_page_response_is_not_cached(self):
		renderer = Mock(return_value=HTMLResponse("<main></main>"))

		with patch.object(pages, "render_page", renderer):
			response = await self.client.get("/media")

		self.assertEqual(response.status_code, 200, response.text)
		self.assertEqual(response.headers.get("Cache-Control"), "no-store")