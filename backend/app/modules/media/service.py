# backend/app/modules/media/service.py

"""Загрузка, чтение и удаление медиа-ассетов; чтение заданий генерации.

Файлы лежат в закрытом каталоге ``frontend/uploads/private/media`` и выдаются
только маршрутом ``/media/assets/{id}/file`` после проверки прав: статическая
раздача этот каталог не открывает.

Содержимое проверяется по реальным байтам (Pillow), а имя файла формирует
только сервер — исходное имя посетителя остаётся справочным полем.
"""

from __future__ import annotations

import asyncio
from io import BytesIO
from pathlib import Path
from typing import Protocol
from uuid import UUID, uuid4

from PIL import Image, UnidentifiedImageError
from sqlalchemy import delete, or_, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import lazyload

from backend.app.core.paths import UPLOADS_DIR
from backend.app.modules.media.errors import (
    InvalidMedia,
    MediaNotFound,
    MediaTooLarge,
)
from backend.app.modules.media.models import AIGenerationJob, UploadedAsset


MEDIA_ROOT = (UPLOADS_DIR / "private" / "media").resolve()
ASSET_URL_PREFIX = "/media/assets"

# Формат определяется по байтам, а не по заявленному Content-Type.
_FORMATS: dict[str, tuple[str, str]] = {
    "JPEG": ("image/jpeg", ".jpg"),
    "PNG": ("image/png", ".png"),
    "WEBP": ("image/webp", ".webp"),
    "GIF": ("image/gif", ".gif"),
}


class MediaUpload(Protocol):
    filename: str | None

    async def read(self, size: int = -1) -> bytes:
        ...


def asset_path(asset_id: UUID, extension: str) -> Path:
    """Путь файла ассета внутри закрытого хранилища."""
    return MEDIA_ROOT / asset_id.hex[:2] / f"{asset_id}{extension}"


def _inspect_image(contents: bytes, *, max_bytes: int) -> tuple[str, str, int | None, int | None]:
    """Проверить реальные байты; вернуть mime, расширение и размеры."""
    if not contents:
        raise InvalidMedia("Выбран пустой файл.")

    if len(contents) > max_bytes:
        raise MediaTooLarge()

    try:
        with Image.open(BytesIO(contents)) as source:
            format_name = (source.format or "").upper()

            if format_name not in _FORMATS:
                raise InvalidMedia("Поддерживаются изображения JPEG, PNG, WebP и GIF.")

            source.load()
            width, height = source.size
            mime_type, extension = _FORMATS[format_name]
            return mime_type, extension, width, height

    except (UnidentifiedImageError, OSError, SyntaxError, ValueError, Image.DecompressionBombError) as exc:
        raise InvalidMedia("Выберите корректное изображение JPEG, PNG, WebP или GIF.") from exc


async def read_upload(upload: MediaUpload, *, max_bytes: int) -> bytes:
    """Прочитать загруженный файл, не допуская чтения сверх лимита."""
    if not upload.filename:
        raise InvalidMedia("Не удалось определить имя файла.")

    contents = await upload.read(max_bytes + 1)

    if len(contents) > max_bytes:
        raise MediaTooLarge()

    return contents


async def save_asset(
    session: AsyncSession,
    uploader_id: UUID,
    *,
    original_filename: str,
    contents: bytes,
    max_bytes: int,
    is_public: bool = False,
    ai_prompt: str | None = None,
) -> UploadedAsset:
    """Проверить изображение, сохранить файл и зарегистрировать ассет.

    Файл пишется до записи в базу: сбой записи откатывает транзакцию, а
    сбой базы оставляет сиротский файл, который удаляет очистка.
    """
    mime_type, extension, width, height = await asyncio.to_thread(
        _inspect_image, contents, max_bytes=max_bytes
    )

    asset_id = uuid4()
    path = asset_path(asset_id, extension)
    await asyncio.to_thread(_write_file, path, contents)

    asset = UploadedAsset(
        id=asset_id,
        uploader_id=uploader_id,
        storage_path=str(path),
        original_filename=original_filename[:255],
        mime_type=mime_type,
        file_size_bytes=len(contents),
        width_px=width,
        height_px=height,
        is_public=is_public,
        usage_rights="public" if is_public else "private",
        ai_prompt=ai_prompt,
    )
    session.add(asset)

    try:
        await session.flush()
    except BaseException:
        await asyncio.to_thread(remove_asset_file, asset)
        raise

    return asset


def _write_file(path: Path, contents: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)

    with path.open("xb") as destination:
        destination.write(contents)
        destination.flush()


def remove_asset_file(asset: UploadedAsset) -> None:
    """Удалить файл ассета, если он внутри закрытого хранилища."""
    path = Path(asset.storage_path)

    try:
        path.relative_to(MEDIA_ROOT)
    except ValueError:
        return

    path.unlink(missing_ok=True)


def build_asset_read(asset: UploadedAsset):
    """Собрать ответ с адресом выдачи файла."""
    from backend.app.modules.media.schemas import UploadedAssetRead

    return UploadedAssetRead.model_validate(asset).model_copy(
        update={"file_url": f"{ASSET_URL_PREFIX}/{asset.id}/file"}
    )


async def list_assets(
    session: AsyncSession,
    viewer_id: UUID,
    *,
    limit: int = 50,
    offset: int = 0,
) -> list[UploadedAsset]:
    query = (
        select(UploadedAsset)
        .options(lazyload("*"))
        .where(
            or_(UploadedAsset.is_public.is_(True), UploadedAsset.uploader_id == viewer_id)
        )
        .order_by(UploadedAsset.created_at.desc())
        .offset(offset)
        .limit(limit)
    )
    result = await session.execute(query)
    return list(result.scalars().all())


async def get_asset(session: AsyncSession, asset_id: UUID, viewer_id: UUID) -> UploadedAsset:
    query = (
        select(UploadedAsset)
        .options(lazyload("*"))
        .where(
            UploadedAsset.id == asset_id,
            or_(UploadedAsset.is_public.is_(True), UploadedAsset.uploader_id == viewer_id),
        )
    )
    asset = (await session.execute(query)).scalar_one_or_none()

    if asset is None:
        raise MediaNotFound("Файл не найден.")

    return asset


async def read_asset_file(asset: UploadedAsset) -> bytes:
    """Прочитать байты файла ассета только из закрытого хранилища."""
    path = Path(asset.storage_path)

    try:
        path.relative_to(MEDIA_ROOT)
    except ValueError:
        raise MediaNotFound("Файл недоступен.") from None

    if not path.is_file():
        raise MediaNotFound("Файл не найден на диске.")

    return await asyncio.to_thread(path.read_bytes)


async def delete_asset(session: AsyncSession, asset_id: UUID, uploader_id: UUID) -> UploadedAsset:
    """Удалить запись и файл. Право — только у загрузившего."""
    asset = (
        await session.execute(
            select(UploadedAsset)
            .options(lazyload("*"))
            .where(UploadedAsset.id == asset_id)
            .with_for_update()
        )
    ).scalar_one_or_none()

    if asset is None:
        raise MediaNotFound("Файл не найден.")

    if asset.uploader_id != uploader_id:
        raise MediaNotFound("Файл не найден.")

    await session.delete(asset)
    await session.flush()
    return asset


# --------------------------------------------------------------------------- #
#  Задания AI-генерации (чтение)
# --------------------------------------------------------------------------- #

async def list_ai_jobs(
    session: AsyncSession,
    owner_id: UUID,
    *,
    limit: int = 50,
    offset: int = 0,
) -> list[AIGenerationJob]:
    query = (
        select(AIGenerationJob)
        .options(lazyload("*"))
        .where(AIGenerationJob.owner_id == owner_id)
        .order_by(AIGenerationJob.created_at.desc())
        .offset(offset)
        .limit(limit)
    )
    result = await session.execute(query)
    return list(result.scalars().all())


async def get_ai_job(session: AsyncSession, job_id: UUID, owner_id: UUID) -> AIGenerationJob:
    job = (
        await session.execute(
            select(AIGenerationJob)
            .options(lazyload("*"))
            .where(AIGenerationJob.id == job_id, AIGenerationJob.owner_id == owner_id)
        )
    ).scalar_one_or_none()

    if job is None:
        raise MediaNotFound("Задание генерации не найдено.")

    return job
