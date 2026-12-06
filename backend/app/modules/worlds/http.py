# backend/app/modules/worlds/http.py

"""Завершение транзакций миров и преобразование ожидаемых ошибок в HTTP."""

from __future__ import annotations
import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from fastapi import HTTPException
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession
from backend.app.modules.worlds.errors import WorldConflict, WorldError, WorldIncompatible, WorldNotFound


log = logging.getLogger(__name__)


def _http_error(status_code: int, detail: str) -> HTTPException:
	return HTTPException(status_code=status_code, detail=detail, headers={"Cache-Control": "no-store"})


@asynccontextmanager
async def world_operation(session: AsyncSession, *, write: bool = False) -> AsyncIterator[None]:
	"""commit на успехе изменения, rollback на любой ошибке."""
	try:
		yield

		if write:
			await session.commit()
		else:
			await session.rollback()

	except WorldNotFound as exc:
		await session.rollback()
		raise _http_error(404, str(exc)) from None

	except WorldIncompatible as exc:
		await session.rollback()
		raise _http_error(409, str(exc)) from None

	except WorldConflict as exc:
		await session.rollback()
		raise _http_error(409, str(exc)) from None

	except IntegrityError as exc:
		await session.rollback()
		code = getattr(exc.orig, "sqlstate", None) or getattr(exc.orig, "pgcode", None)

		if code == "23505":
			raise _http_error(409, "Мир с таким названием или кодом уже существует") from None

		if code == "23503":
			raise _http_error(409, "Изменение конфликтует со связанными данными") from None

		log.exception("Нарушение ограничений при изменении мира")
		raise _http_error(500, "Не удалось сохранить мир") from None

	except WorldError:
		await session.rollback()
		raise

	except BaseException:
		await session.rollback()
		raise
