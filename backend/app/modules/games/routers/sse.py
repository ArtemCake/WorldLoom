# backend/app/modules/games/routers/sse.py

"""SSE endpoint for realtime game session updates."""

from __future__ import annotations

import asyncio
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Request
from fastapi.responses import StreamingResponse
from sqlalchemy.ext.asyncio import AsyncSession

from backend.app.infrastructure.database.session import get_async_session
from backend.app.modules.auth.dependencies import get_current_user
from backend.app.modules.games.services import lobby_service
from backend.app.modules.games.services.event_bus import event_bus
from backend.app.modules.users.models.user import User

router = APIRouter(prefix="/games", tags=["game-sse"])

GameUser = Annotated[User, Depends(get_current_user)]
GameSession = Annotated[AsyncSession, Depends(get_async_session)]


@router.get("/{game_id}/events")
async def game_events_stream(
    game_id: UUID,
    user: GameUser,
    session: GameSession,
) -> StreamingResponse:
    """SSE stream for game session realtime events.
    
    Subscribes to game session events and streams them to the client.
    Client must be a member of the game (master or participant).
    
    Events include:
    - chat.message_created: New chat message
    - combat.state_changed: Combat state updated
    - map.token_moved: Token moved on map
    - session.state_changed: Session state changed
    """
    # Verify user has access to the game.
    game = await lobby_service.get_game(session, game_id, user.id)
    
    # Check if user is master or participant.
    is_master = game.master_id == user.id
    is_participant = await _is_game_participant(session, game_id, user.id)
    
    if not (is_master or is_participant):
        # Return 403 Forbidden.
        from fastapi import HTTPException
        raise HTTPException(status_code=403, detail="Access denied")
    
    # Subscribe to events.
    queue = await event_bus.subscribe(game_id)
    
    async def event_stream():
        """Generate SSE events from queue."""
        try:
            while True:
                event = await queue.get()
                
                if event is None:
                    # Sentinel value: stop streaming.
                    break
                
                yield event.to_sse()
        except asyncio.CancelledError:
            # Client disconnected.
            pass
        finally:
            # Unsubscribe on cleanup.
            await event_bus.unsubscribe(game_id, queue)
    
    return StreamingResponse(
        event_stream(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no",  # Disable nginx buffering.
        },
    )


async def _is_game_participant(session: AsyncSession, game_id: UUID, user_id: UUID) -> bool:
    """Check if user is a participant in the game.
    
    Queries the game_participants table.
    """
    from backend.app.modules.games.models import GameParticipant
    
    result = await session.execute(
        select(GameParticipant)
        .where(GameParticipant.game_id == game_id)
        .where(GameParticipant.user_id == user_id)
        .limit(1)
    )
    return result.scalar_one_or_none() is not None