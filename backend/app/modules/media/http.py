# backend/app/modules/media/http.py

"""HTTP-обёртка для медиа-модуля."""

from __future__ import annotations

import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from fastapi import HTTPException
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession
from backend.app.modules.media.errors import (
    InvalidMedia,
    MediaConflict,
    MediaNotFound,
    MediaTooLarge,
)


log = logging.getLogger(__name__)


def _http_error(status_code: int, detail: str) -> HTTPException:
    return HTTPException(status_code=status_code, detail=detail, headers={"Cache-Control": "no-store"})


def _sqlstate(error: IntegrityError) -> str | None:
    original = error.orig
    cause = getattr(original, "__cause__", None)
    return (
        getattr(original, "sqlstate", None)
        or getattr(original, "pgcode", None)
        or getattr(cause, "sqlstate", None)
        or getattr(cause, "pgcode", None)
    )


@asynccontextmanager
async def media_operation(session: AsyncSession, *, write: bool = False) -> AsyncIterator[None]:
    try:
        yield

        if write:
            await session.commit()
        else:
            await session.rollback()
    except MediaNotFound as exc:
        await session.rollback()
        raise _http_error(404, str(exc)) from None
    except MediaConflict as exc:
        await session.rollback()
        raise _http_error(409, str(exc)) from None
    except InvalidMedia as exc:
        await session.rollback()
        raise _http_error(400, str(exc)) from None
    except MediaTooLarge as exc:
        await session.rollback()
        raise _http_error(413, str(exc)) from None
    except IntegrityError as exc:
        await session.rollback()
        sql_state = _sqlstate(exc)
        if sql_state in ("23505", "23503"):
            raise _http_error(409, "Связанные данные не найдены или уже существуют.") from None
        raise _http_error(500, "Ошибка сохранения данных.") from exc
    except Exception as exc:
        await session.rollback()
        raise _http_error(500, "Внутренняя ошибка при обработке запроса.") from exc
