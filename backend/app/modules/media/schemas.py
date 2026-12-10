# backend/app/modules/media/schemas.py

"""Контракты чтения медиа-ассетов и заданий AI-генерации."""

from __future__ import annotations

from datetime import datetime
from uuid import UUID

from pydantic import BaseModel, ConfigDict


class UploadedAssetRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    uploader_id: UUID
    original_filename: str
    mime_type: str
    file_size_bytes: int
    width_px: int | None = None
    height_px: int | None = None
    is_public: bool
    usage_rights: str
    ai_prompt: str | None = None
    # Адрес выдачи файла подставляет сервис (build_asset_read), в модели его нет.
    file_url: str = ""
    created_at: datetime


class AIGenerationJobRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    owner_id: UUID
    model_used: str
    prompt: str
    negative_prompt: str | None = None
    status: str
    priority: int
    cost_credits: int
    progress_percent: int
    result_metadata_json: dict | None = None
    error_log: str | None = None
    created_at: datetime
    updated_at: datetime
    completed_at: datetime | None = None
