# backend/app/modules/games/routers/sse.py

"""SSE endpoint for realtime game session updates.

Односторонний поток событий от сервера к клиенту (ТЗ §14.2: живое
обновление чата и состояния стола). Доступ проверяется lobby_service.get_game:
мастер или активный участник партии, иначе GameAccessDenied → 403.

Сессия БД используется только до начала стриминга (проверка доступа);
внутри генератора событий запрос к БД не выполняется, поэтому её жизненный
цикл, управляемый зависимостью, завершению стрима не мешает.
"""

from __future__ import annotations

import asyncio
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends
from fastapi.responses import StreamingResponse
from sqlalchemy.ext.asyncio import AsyncSession

from backend.app.infrastructure.database.session import get_async_session
from backend.app.modules.auth.dependencies import get_current_user
from backend.app.modules.games.services import lobby_service
from backend.app.modules.games.services.event_bus import event_bus
from backend.app.modules.users.models.user import User
from backend.app.web.exception_handlers import GameErrorRoute

router = APIRouter(prefix="/games", tags=["game-sse"], route_class=GameErrorRoute)

GameUser = Annotated[User, Depends(get_current_user)]
GameSession = Annotated[AsyncSession, Depends(get_async_session)]


@router.get("/{game_id}/events", operation_id="streamGameEvents")
async def game_events_stream(
    game_id: UUID,
    user: GameUser,
    session: GameSession,
) -> StreamingResponse:
    """Поток событий игровой игры: чат, бой, токены, сессия.

    Клиент обязан быть мастером игры или активным участником партии.
    События доставляются в формате Server-Sent Events:
    ``data: {"type": ..., "payload": ..., "timestamp": ...}``.
    """
    # Доступ: мастер или участник; GameAccessDenied/GameNotFound
    # обрабатываются GameErrorRoute в 403/404.
    await lobby_service.get_game(session, game_id, user.id)

    # Подписка на события игры.
    queue = await event_bus.subscribe(game_id)

    async def event_stream():
        """Генератор событий SSE из очереди подписки."""
        try:
            while True:
                event = await queue.get()

                if event is None:
                    # Сигнальное значение: остановить стрим.
                    break

                yield event.to_sse()
        except asyncio.CancelledError:
            # Клиент отключился.
            pass
        finally:
            # Отписка при завершении стрима.
            await event_bus.unsubscribe(game_id, queue)

    return StreamingResponse(
        event_stream(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no",  # Отключить буферизацию nginx.
        },
    )