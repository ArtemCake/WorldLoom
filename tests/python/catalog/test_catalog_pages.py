# tests/python/catalog/test_catalog_pages.py

"""HTML-страницы каталога: маршруты ссылок меню и выбор шаблона.

Страницы отдают оболочку, а данные подгружает клиент, поэтому проверяется
именно контракт: путь отвечает 200, вызывается нужный шаблон и в контекст
попадают вид справочника и его заголовок.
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
from backend.app.modules.catalog import pages


REFERENCE_ROUTES = {
    "/bestiary": ("creatures", "Бестиарий"),
    "/spells": ("spells", "Заклинания"),
    "/magic-schools": ("magic-schools", "Школы магии"),
    "/races": ("races", "Расы"),
    "/classes": ("classes", "Классы"),
    "/subclasses": ("subclasses", "Подклассы"),
    "/backgrounds": ("backgrounds", "Предыстории"),
    "/traits": ("feats", "Черты"),
    "/origins": ("origins", "Происхождения"),
    "/abilities": ("abilities", "Способности"),
    "/equipment": ("equipment", "Снаряжение"),
    "/languages": ("languages", "Языки"),
    "/effects": ("effects", "Эффекты"),
}

SIMPLE_ROUTES = {
    "/npcs": "catalog/npcs.html",
    "/lore": "catalog/lore.html",
    "/friends": "catalog/friends.html",
    "/dm-tools": "catalog/dm-tools.html",
    "/content-management": "catalog/content-management.html",
}


class CatalogPageTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.app = FastAPI()
        self.app.include_router(pages.router)

        async def anonymous():
            return None

        async def csrf_dependency():
            return None

        self.app.dependency_overrides[get_optional_user] = anonymous
        self.app.dependency_overrides[CsrfProtect] = csrf_dependency

        self.client = AsyncClient(transport=ASGITransport(app=self.app), base_url="http://test")
        self.addAsyncCleanup(self.client.aclose)

    async def test_reference_routes_render_shared_template(self):
        for path, (kind, title) in REFERENCE_ROUTES.items():
            with self.subTest(path=path):
                renderer = Mock(return_value=HTMLResponse("<main></main>"))

                with patch.object(pages, "render_page", renderer):
                    response = await self.client.get(path)

                self.assertEqual(response.status_code, 200, response.text)

                args = renderer.call_args.args
                self.assertEqual(args[1], "catalog/reference.html")
                self.assertEqual(args[2]["catalog_kind"], kind)
                self.assertEqual(args[2]["catalog_title"], title)

    async def test_simple_routes_render_their_templates(self):
        for path, template in SIMPLE_ROUTES.items():
            with self.subTest(path=path):
                renderer = Mock(return_value=HTMLResponse("<main></main>"))

                with patch.object(pages, "render_page", renderer):
                    response = await self.client.get(path)

                self.assertEqual(response.status_code, 200, response.text)
                self.assertEqual(renderer.call_args.args[1], template)

    async def test_user_is_passed_to_context(self):
        actor = SimpleNamespace(id="user-1")

        async def logged_in():
            return actor

        self.app.dependency_overrides[get_optional_user] = logged_in

        renderer = Mock(return_value=HTMLResponse("<main></main>"))

        with patch.object(pages, "render_page", renderer):
            response = await self.client.get("/races")

        self.assertEqual(response.status_code, 200, response.text)
        self.assertIs(renderer.call_args.args[2]["user"], actor)
