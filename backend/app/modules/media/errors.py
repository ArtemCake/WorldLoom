# backend/app/modules/media/errors.py

"""Доменные ошибки медиа-модуля."""

from __future__ import annotations


class MediaError(Exception):
    """Базовая ошибка медиа-модуля."""


class MediaNotFound(MediaError):
    """Запись не найдена или недоступна зрителю."""


class MediaConflict(MediaError):
    """Действие противоречит текущему состоянию записи."""


class InvalidMedia(MediaError):
    """Файл не проходит проверку содержимого."""


class MediaTooLarge(MediaError):
    """Файл превышает допустимый размер."""

    def __init__(self, message: str = "Файл превышает допустимый размер.") -> None:
        super().__init__(message)
