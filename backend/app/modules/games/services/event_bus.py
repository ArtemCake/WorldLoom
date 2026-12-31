# backend/app/modules/games/services/event_bus.py

"""In-memory event bus for game session realtime updates via SSE.

Simple pub/sub system for broadcasting events to connected clients.
Each game session has its own event stream. Clients subscribe via SSE
endpoint and receive events when game state changes.
"""

from __future__ import annotations

import asyncio
import json
from collections import defaultdict
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any
from uuid import UUID


@dataclass(frozen=True)
class GameEvent:
    """Single event for broadcast to game session subscribers."""
    
    event_type: str
    payload: dict[str, Any]
    timestamp: datetime
    
    def to_sse(self) -> str:
        """Format event as SSE message."""
        data = {
            "type": self.event_type,
            "payload": self.payload,
            "timestamp": self.timestamp.isoformat(),
        }
        return f"data: {json.dumps(data, ensure_ascii=False)}\n\n"


class GameEventBus:
    """In-memory event bus for game sessions.
    
    Manages subscriber queues per game session. Each subscriber gets
    its own asyncio.Queue for async iteration. Events are broadcast
    to all subscribers of a game session.
    """
    
    def __init__(self):
        """Initialize empty event bus."""
        self._subscribers: dict[UUID, list[asyncio.Queue[GameEvent]]] = defaultdict(list)
        self._lock = asyncio.Lock()
    
    async def subscribe(self, game_id: UUID) -> asyncio.Queue[GameEvent]:
        """Subscribe to game session events.
        
        Returns a queue that will receive events for this game session.
        Caller must iterate over the queue to receive events.
        """
        async with self._lock:
            queue: asyncio.Queue[GameEvent] = asyncio.Queue()
            self._subscribers[game_id].append(queue)
            return queue
    
    async def unsubscribe(self, game_id: UUID, queue: asyncio.Queue[GameEvent]) -> None:
        """Unsubscribe from game session events.
        
        Removes the queue from the subscriber list.
        """
        async with self._lock:
            if game_id in self._subscribers:
                try:
                    self._subscribers[game_id].remove(queue)
                except ValueError:
                    pass
                
                # Clean up empty lists.
                if not self._subscribers[game_id]:
                    del self._subscribers[game_id]
    
    async def publish(self, game_id: UUID, event_type: str, payload: dict[str, Any]) -> None:
        """Publish event to all subscribers of a game session.
        
        Creates a GameEvent and puts it in all subscriber queues.
        Queues that are full will drop the event (non-blocking).
        """
        event = GameEvent(
            event_type=event_type,
            payload=payload,
            timestamp=datetime.now(timezone.utc),
        )
        
        async with self._lock:
            queues = self._subscribers.get(game_id, [])
        
        for queue in queues:
            try:
                # Non-blocking put: drop event if queue is full.
                queue.put_nowait(event)
            except asyncio.QueueFull:
                # Queue is full, subscriber is too slow. Drop event.
                pass
    
    async def close_subscriber(self, queue: asyncio.Queue[GameEvent]) -> None:
        """Signal subscriber to stop iterating.
        
        Puts a sentinel value to unblock the queue iteration.
        """
        try:
            queue.put_nowait(None)
        except asyncio.QueueFull:
            pass


# Global event bus instance.
event_bus = GameEventBus()