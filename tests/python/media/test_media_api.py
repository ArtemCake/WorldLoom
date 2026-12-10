# tests/python/media/test_media_api.py

"""HTTP-граница медиа-модуля без PostgreSQL.

Проверяют: без входа — 401; чужая закрытая запись — 404; ответ с файлом
несёт `X-Content-Type-Options: nosniff`; превышение размера — 413;
удаление подтверждается 204.
"""

from __future__ import annotations

import unittest
from datetime import datetime, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch
from uuid import uuid4

from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient

from backend.app.core.settings import WebAppSettings
from backend.app.infrastructure.database.session import get_async_session
from backend.app.modules.auth.dependencies import get_current_user
from backend.app.modules.auth.http import get_auth_settings
from backend.app.modules.media import api as media_api
from backend.app.modules.media.errors import MediaNotFound, MediaTooLarge
from backend.app.web.csrf import enforce_csrf


class FakeSession:
    def __init__(self):
        self.new = set()
        self.dirty = set()
        self.deleted = set()
        self.commit = AsyncMock()
        self.rollback = AsyncMock()


def asset_row(**overrides):
    values = dict(
        id=uuid4(),
        uploader_id=uuid4(),
        original_filename="image.png",
        mime_type="image/png",
        file_size_bytes=128,
        width_px=4,
        height_px=3,
        is_public=False,
        usage_rights="private",
        ai_prompt=None,
        created_at=datetime.now(timezone.utc),
    )
    values.update(overrides)
    return SimpleNamespace(**values)


class MediaApiTests(unittest.IsolatedAsyncioTestCase):
    async def build_client(self, *, user=None, authenticated=True):
        self.session = FakeSession()
        app = FastAPI()
        app.include_router(media_api.router)

        async def session_dependency():
            yield self.session

        async def settings_dependency():
            return SimpleNamespace(MEDIA_MAX_BYTES=1024)

        app.dependency_overrides[get_async_session] = session_dependency
        app.dependency_overrides[get_auth_settings] = settings_dependency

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

    async def test_list_assets_returns_rows(self):
        user = self.actor()
        client = await self.build_client(user=user)
        row = asset_row(uploader_id=user.id)
        mock = AsyncMock(return_value=[row])

        with patch.object(media_api, "list_assets", mock):
            response = await client.get("/media/assets")

        self.assertEqual(response.status_code, 200, response.text)
        body = response.json()
        self.assertEqual(body[0]["id"], str(row.id))
        self.assertEqual(body[0]["file_url"], f"/media/assets/{row.id}/file")
        self.assertEqual(response.headers["cache-control"], "no-store")

    async def test_foreign_asset_is_not_found(self):
        user = self.actor()
        client = await self.build_client(user=user)
        mock = AsyncMock(side_effect=MediaNotFound("Файл не найден."))

        with patch.object(media_api, "get_asset", mock):
            response = await client.get(f"/media/assets/{uuid4()}")

        self.assertEqual(response.status_code, 404)

    async def test_download_sets_nosniff(self):
        user = self.actor()
        client = await self.build_client(user=user)
        row = asset_row(uploader_id=user.id, is_public=True)

        with patch.object(media_api, "get_asset", AsyncMock(return_value=row)), \
                patch.object(media_api, "read_asset_file", AsyncMock(return_value=b"png-bytes")):
            response = await client.get(f"/media/assets/{row.id}/file")

        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.content, b"png-bytes")
        self.assertEqual(response.headers["content-type"], "image/png")
        self.assertEqual(response.headers["x-content-type-options"], "nosniff")
        self.assertIn("inline;", response.headers["content-disposition"])

    # ---------- загрузка ----------

    async def test_upload_requires_login(self):
        client = await self.build_client(authenticated=False)
        response = await client.post(
            "/media/assets",
            files={"file": ("image.png", b"data", "image/png")},
        )
        self.assertEqual(response.status_code, 401, response.text)

    async def test_upload_rejects_oversized_file(self):
        user = self.actor()
        client = await self.build_client(user=user)
        mock = AsyncMock()

        with patch.object(media_api, "save_asset", mock):
            response = await client.post(
                "/media/assets",
                files={"file": ("big.png", b"x" * 2048, "image/png")},
            )

        self.assertEqual(response.status_code, 413, response.text)
        mock.assert_not_awaited()

    async def test_upload_returns_201(self):
        user = self.actor()
        client = await self.build_client(user=user)
        row = asset_row(uploader_id=user.id)
        mock = AsyncMock(return_value=row)

        with patch.object(media_api, "save_asset", mock):
            response = await client.post(
                "/media/assets",
                files={"file": ("image.png", b"x" * 16, "image/png")},
            )

        self.assertEqual(response.status_code, 201, response.text)
        self.assertEqual(response.json()["id"], str(row.id))
        self.session.commit.assert_awaited_once()

    # ---------- удаление ----------

    async def test_delete_returns_204(self):
        user = self.actor()
        client = await self.build_client(user=user)
        row = asset_row(uploader_id=user.id)

        with patch.object(media_api, "delete_asset", AsyncMock(return_value=row)), \
                patch.object(media_api, "remove_asset_file") as remove:
            response = await client.delete(f"/media/assets/{row.id}")

        self.assertEqual(response.status_code, 204, response.text)
        remove.assert_called_once_with(row)

    # ---------- AI-задания ----------

    async def test_ai_jobs_require_login(self):
        client = await self.build_client(authenticated=False)
        response = await client.get("/media/ai-jobs")
        self.assertEqual(response.status_code, 401, response.text)


if __name__ == "__main__":
    unittest.main()
