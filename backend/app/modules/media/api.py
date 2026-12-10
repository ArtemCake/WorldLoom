# backend/app/modules/media/api.py

"""HTTP API медиа-ассетов и заданий AI-генерации.

Загрузка и удаление доступны только владельцу; чтение — владельцу и всем
для публичных ассетов. Файл выдаётся маршрутом ``/media/assets/{id}/file``
с заголовком ``X-Content-Type-Options: nosniff``.
"""

from __future__ import annotations

import asyncio
from typing import Annotated
from urllib.parse import quote
from uuid import UUID

from fastapi import APIRouter, Depends, File, Form, Query, Response, UploadFile
from sqlalchemy.ext.asyncio import AsyncSession

from backend.app.core.settings import WebAppSettings
from backend.app.infrastructure.database.session import get_async_session
from backend.app.modules.auth.dependencies import get_current_user
from backend.app.modules.auth.http import get_auth_settings
from backend.app.modules.media.http import media_operation
from backend.app.modules.media.schemas import AIGenerationJobRead, UploadedAssetRead
from backend.app.modules.media.service import (
    build_asset_read,
    delete_asset,
    get_ai_job,
    get_asset,
    list_ai_jobs,
    list_assets,
    read_asset_file,
    read_upload,
    remove_asset_file,
    save_asset,
)
from backend.app.modules.users.models.user import User
from backend.app.web.csrf import enforce_csrf


SessionDependency = Annotated[AsyncSession, Depends(get_async_session)]
CurrentUser = Annotated[User, Depends(get_current_user)]
MediaSettings = Annotated[WebAppSettings, Depends(get_auth_settings)]


router = APIRouter(prefix="/media", tags=["media"])


# --------------------------------------------------------------------------- #
#  Assets
# --------------------------------------------------------------------------- #

@router.post(
    "/assets",
    response_model=UploadedAssetRead,
    status_code=201,
    operation_id="uploadMediaAsset",
    dependencies=[Depends(enforce_csrf)],
)
async def upload_asset_endpoint(
    response: Response,
    session: SessionDependency,
    current_user: CurrentUser,
    settings: MediaSettings,
    file: UploadFile = File(...),
    is_public: bool = Form(default=False),
    ai_prompt: str | None = Form(default=None),
) -> UploadedAssetRead:
    response.headers["Cache-Control"] = "no-store"

    async with media_operation(session, write=True):
        contents = await read_upload(file, max_bytes=settings.MEDIA_MAX_BYTES)
        asset = await save_asset(
            session,
            current_user.id,
            original_filename=file.filename or "image",
            contents=contents,
            max_bytes=settings.MEDIA_MAX_BYTES,
            is_public=is_public,
            ai_prompt=ai_prompt,
        )
        return build_asset_read(asset)


@router.get("/assets", response_model=list[UploadedAssetRead], operation_id="listMediaAssets")
async def list_assets_endpoint(
    response: Response,
    session: SessionDependency,
    current_user: CurrentUser,
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
) -> list[UploadedAssetRead]:
    response.headers["Cache-Control"] = "no-store"

    async with media_operation(session):
        assets = await list_assets(session, current_user.id, limit=limit, offset=offset)
        return [build_asset_read(asset) for asset in assets]


@router.get(
    "/assets/{asset_id}",
    response_model=UploadedAssetRead,
    operation_id="getMediaAsset",
)
async def get_asset_endpoint(
    asset_id: UUID,
    response: Response,
    session: SessionDependency,
    current_user: CurrentUser,
) -> UploadedAssetRead:
    response.headers["Cache-Control"] = "no-store"

    async with media_operation(session):
        asset = await get_asset(session, asset_id, current_user.id)
        return build_asset_read(asset)


@router.get("/assets/{asset_id}/file", operation_id="downloadMediaAsset")
async def download_asset_endpoint(
    asset_id: UUID,
    session: SessionDependency,
    current_user: CurrentUser,
) -> Response:
    async with media_operation(session):
        asset = await get_asset(session, asset_id, current_user.id)
        contents = await read_asset_file(asset)

        cache = "public, max-age=86400" if asset.is_public else "private, max-age=3600"
        filename = quote(asset.original_filename, safe="")
        headers = {
            "Cache-Control": cache,
            "X-Content-Type-Options": "nosniff",
            "Content-Disposition": f"inline; filename*=UTF-8''{filename}",
        }
        return Response(content=contents, media_type=asset.mime_type, headers=headers)


@router.delete(
    "/assets/{asset_id}",
    status_code=204,
    operation_id="deleteMediaAsset",
    dependencies=[Depends(enforce_csrf)],
)
async def delete_asset_endpoint(
    asset_id: UUID,
    response: Response,
    session: SessionDependency,
    current_user: CurrentUser,
) -> Response:
    response.headers["Cache-Control"] = "no-store"

    async with media_operation(session, write=True):
        asset = await delete_asset(session, asset_id, current_user.id)

    # Файл удаляется только после подтверждённой записи: откат транзакции
    # не должен оставить ассет без файла.
    await asyncio.to_thread(remove_asset_file, asset)
    return Response(status_code=204)


# --------------------------------------------------------------------------- #
#  AI generation jobs (read-only)
# --------------------------------------------------------------------------- #

@router.get(
    "/ai-jobs",
    response_model=list[AIGenerationJobRead],
    operation_id="listAiGenerationJobs",
)
async def list_ai_jobs_endpoint(
    response: Response,
    session: SessionDependency,
    current_user: CurrentUser,
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
) -> list[AIGenerationJobRead]:
    response.headers["Cache-Control"] = "no-store"

    async with media_operation(session):
        jobs = await list_ai_jobs(session, current_user.id, limit=limit, offset=offset)
        return [AIGenerationJobRead.model_validate(job) for job in jobs]


@router.get(
    "/ai-jobs/{job_id}",
    response_model=AIGenerationJobRead,
    operation_id="getAiGenerationJob",
)
async def get_ai_job_endpoint(
    job_id: UUID,
    response: Response,
    session: SessionDependency,
    current_user: CurrentUser,
) -> AIGenerationJobRead:
    response.headers["Cache-Control"] = "no-store"

    async with media_operation(session):
        job = await get_ai_job(session, job_id, current_user.id)
        return AIGenerationJobRead.model_validate(job)
