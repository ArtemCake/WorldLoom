# tests/python/media/test_media_service.py

"""Интеграционные тесты медиа-сервиса на PostgreSQL.

Проверяют проверку содержимого по байтам, видимость ассетов, удаление
файла владельцем и изоляцию заданий AI-генерации.
"""

from __future__ import annotations

import os
import tempfile
import unittest
from io import BytesIO
from pathlib import Path
from unittest.mock import patch
from uuid import uuid4

from PIL import Image
from sqlalchemy import insert, select, text
from sqlalchemy.engine import make_url
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.pool import NullPool

from backend.app.infrastructure.database.model_registry import configure_models

configure_models()

from backend.app.modules.media import service as media_service
from backend.app.modules.media.errors import InvalidMedia, MediaNotFound, MediaTooLarge
from backend.app.modules.media.models import AIGenerationJob, UploadedAsset
from backend.app.modules.media.service import (
    build_asset_read,
    delete_asset,
    get_ai_job,
    get_asset,
    list_ai_jobs,
    list_assets,
    read_asset_file,
    remove_asset_file,
    save_asset,
)
from tests.python.rules.pg_support import (
    USER_INSERT_SQL,
    PostgresTestCase,
    apply_migrations,
    require_connection,
    user_values,
)


def png_bytes(width: int = 4, height: int = 3) -> bytes:
    buffer = BytesIO()
    with Image.new("RGB", (width, height), color=(120, 30, 200)) as image:
        image.save(buffer, format="PNG")
    return buffer.getvalue()


def jpeg_bytes() -> bytes:
    buffer = BytesIO()
    with Image.new("RGB", (2, 2), color=(10, 200, 30)) as image:
        image.save(buffer, format="JPEG")
    return buffer.getvalue()


class FakeUpload:
    def __init__(self, contents: bytes, filename: str = "image.png") -> None:
        self._contents = contents
        self.filename = filename

    async def read(self, size: int = -1) -> bytes:
        if size < 0:
            return self._contents
        return self._contents[:size]


class MediaServiceTests(PostgresTestCase):
    async def asyncSetUp(self):
        raw_url = os.environ.get("WORLDLOOM_RULES_TEST_URL")
        if not raw_url:
            raise unittest.SkipTest("Нет WORLDLOOM_RULES_TEST_URL")

        url = make_url(raw_url)
        if url.drivername != "postgresql+asyncpg":
            raise RuntimeError("Должен использоваться postgresql+asyncpg")
        if not url.database or not url.database.endswith(("_test", "_tests")):
            raise RuntimeError("Имя базы должно заканчиваться на _test или _tests")

        await require_connection(url)

        self.schema = f"wl_media_{uuid4().hex}"
        self.owner_id = uuid4()
        self.other_id = uuid4()

        self.admin_engine = create_async_engine(url, poolclass=NullPool, hide_parameters=True)
        self.engine = None
        self.addAsyncCleanup(self.cleanup_database)

        async with self.admin_engine.begin() as connection:
            await connection.execute(text(f'CREATE SCHEMA "{self.schema}"'))

        self.engine = create_async_engine(
            url,
            poolclass=NullPool,
            hide_parameters=True,
            isolation_level="READ COMMITTED",
            connect_args={
                "server_settings": {
                    "search_path": self.schema,
                    "lock_timeout": "5000",
                    "statement_timeout": "10000",
                }
            },
        )
        self.sessions = async_sessionmaker(self.engine, expire_on_commit=False)

        async with self.engine.begin() as connection:
            await connection.run_sync(apply_migrations)
            await connection.execute(USER_INSERT_SQL, user_values(self.owner_id))
            await connection.execute(USER_INSERT_SQL, user_values(self.other_id))

        self.media_root = Path(tempfile.mkdtemp(prefix="wl_media_"))
        self.addCleanup(self._cleanup_media_root)
        self._root_patch = patch.object(media_service, "MEDIA_ROOT", self.media_root.resolve())
        self._root_patch.start()
        self.addCleanup(self._root_patch.stop)

    def _cleanup_media_root(self):
        import shutil

        shutil.rmtree(self.media_root, ignore_errors=True)

    async def cleanup_database(self):
        if self.engine is not None:
            await self.engine.dispose()

        try:
            async with self.admin_engine.begin() as connection:
                await connection.execute(text(f'DROP SCHEMA IF EXISTS "{self.schema}" CASCADE'))
        finally:
            await self.admin_engine.dispose()

    async def _save(self, owner_id, *, contents=None, is_public=False, filename="image.png"):
        async with self.sessions() as session:
            asset = await save_asset(
                session,
                owner_id,
                original_filename=filename,
                contents=contents or png_bytes(),
                max_bytes=1024 * 1024,
                is_public=is_public,
            )
            await session.commit()
            return asset

    # ------------------------------------------------------------------ #
    #  Сохранение
    # ------------------------------------------------------------------ #

    async def test_save_png_creates_file_and_row(self):
        asset = await self._save(self.owner_id)

        self.assertEqual(asset.mime_type, "image/png")
        self.assertEqual((asset.width_px, asset.height_px), (4, 3))
        self.assertFalse(asset.is_public)
        self.assertEqual(asset.usage_rights, "private")
        self.assertTrue(Path(asset.storage_path).is_file())
        self.assertTrue(Path(asset.storage_path).is_relative_to(self.media_root.resolve()))

    async def test_save_jpeg_detected_by_bytes(self):
        asset = await self._save(self.owner_id, contents=jpeg_bytes(), filename="photo.png")

        self.assertEqual(asset.mime_type, "image/jpeg")
        self.assertTrue(asset.storage_path.endswith(".jpg"))

    async def test_save_rejects_non_image(self):
        async with self.sessions() as session:
            with self.assertRaises(InvalidMedia):
                await save_asset(
                    session,
                    self.owner_id,
                    original_filename="notes.txt",
                    contents=b"not an image",
                    max_bytes=1024 * 1024,
                )

    async def test_save_rejects_oversized_file(self):
        async with self.sessions() as session:
            with self.assertRaises(MediaTooLarge):
                await save_asset(
                    session,
                    self.owner_id,
                    original_filename="big.png",
                    contents=png_bytes(64, 64),
                    max_bytes=32,
                )

    # ------------------------------------------------------------------ #
    #  Видимость
    # ------------------------------------------------------------------ #

    async def test_private_asset_hidden_from_other(self):
        await self._save(self.owner_id)

        async with self.sessions() as session:
            self.assertEqual(await list_assets(session, self.other_id), [])

    async def test_public_asset_visible_to_other(self):
        asset = await self._save(self.owner_id, is_public=True)

        async with self.sessions() as session:
            assets = await list_assets(session, self.other_id)

        self.assertEqual([a.id for a in assets], [asset.id])

    async def test_private_asset_not_found_by_direct_id(self):
        asset = await self._save(self.owner_id)

        async with self.sessions() as session:
            with self.assertRaises(MediaNotFound):
                await get_asset(session, asset.id, self.other_id)

    async def test_public_asset_read_by_other(self):
        asset = await self._save(self.owner_id, is_public=True)

        async with self.sessions() as session:
            found = await get_asset(session, asset.id, self.other_id)

        self.assertEqual(found.id, asset.id)

    # ------------------------------------------------------------------ #
    #  Файл
    # ------------------------------------------------------------------ #

    async def test_read_file_returns_saved_bytes(self):
        contents = png_bytes(5, 5)
        asset = await self._save(self.owner_id, contents=contents)

        async with self.sessions() as session:
            found = await get_asset(session, asset.id, self.owner_id)

        self.assertEqual(await read_asset_file(found), contents)

    async def test_read_file_outside_media_root_rejected(self):
        asset = await self._save(self.owner_id)
        asset.storage_path = str(Path(tempfile.gettempdir()) / "outside.png")

        with self.assertRaises(MediaNotFound):
            await read_asset_file(asset)

    async def test_remove_asset_file_ignores_foreign_path(self):
        asset = await self._save(self.owner_id)
        outside = Path(tempfile.gettempdir()) / f"wl_media_outside_{uuid4().hex}.png"
        outside.write_bytes(b"x")
        self.addCleanup(lambda: outside.unlink(missing_ok=True))

        asset.storage_path = str(outside)
        remove_asset_file(asset)

        self.assertTrue(outside.is_file())

    # ------------------------------------------------------------------ #
    #  Удаление
    # ------------------------------------------------------------------ #

    async def test_delete_asset_removes_row(self):
        asset = await self._save(self.owner_id)

        async with self.sessions() as session:
            deleted = await delete_asset(session, asset.id, self.owner_id)
            await session.commit()
            remove_asset_file(deleted)

        self.assertFalse(Path(asset.storage_path).exists())

        async with self.sessions() as session:
            with self.assertRaises(MediaNotFound):
                await get_asset(session, asset.id, self.owner_id)

    async def test_delete_foreign_asset_rejected(self):
        asset = await self._save(self.owner_id)

        async with self.sessions() as session:
            with self.assertRaises(MediaNotFound):
                await delete_asset(session, asset.id, self.other_id)

    # ------------------------------------------------------------------ #
    #  AI-задания
    # ------------------------------------------------------------------ #

    async def test_ai_jobs_scoped_to_owner(self):
        async with self.engine.begin() as connection:
            await connection.execute(
                insert(AIGenerationJob.__table__).values(
                    id=uuid4(),
                    owner_id=self.owner_id,
                    model_used="test-model",
                    prompt="дракон",
                )
            )
            await connection.execute(
                insert(AIGenerationJob.__table__).values(
                    id=uuid4(),
                    owner_id=self.other_id,
                    model_used="test-model",
                    prompt="замок",
                )
            )

        async with self.sessions() as session:
            own_jobs = await list_ai_jobs(session, self.owner_id)
            other_jobs = await list_ai_jobs(session, self.other_id)

        self.assertEqual(len(own_jobs), 1)
        self.assertEqual(own_jobs[0].prompt, "дракон")
        self.assertEqual(len(other_jobs), 1)
        self.assertEqual(other_jobs[0].prompt, "замок")

    async def test_ai_job_of_other_not_found(self):
        job_id = uuid4()
        async with self.engine.begin() as connection:
            await connection.execute(
                insert(AIGenerationJob.__table__).values(
                    id=job_id,
                    owner_id=self.owner_id,
                    model_used="test-model",
                    prompt="дракон",
                )
            )

        async with self.sessions() as session:
            with self.assertRaises(MediaNotFound):
                await get_ai_job(session, job_id, self.other_id)

    # ------------------------------------------------------------------ #
    #  Ответ
    # ------------------------------------------------------------------ #

    async def test_build_asset_read_has_file_url(self):
        asset = await self._save(self.owner_id)
        read = build_asset_read(asset)

        self.assertEqual(read.file_url, f"/media/assets/{asset.id}/file")


if __name__ == "__main__":
    unittest.main()
