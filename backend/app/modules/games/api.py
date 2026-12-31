# backend/app/modules/games/api.py

"""Сборка перенесённых API-маршрутов модуля игр."""

from __future__ import annotations

from fastapi import APIRouter

from backend.app.modules.games.routers.chat import router as chat_router
from backend.app.modules.games.routers.game_state import router as game_state_router
from backend.app.modules.games.routers.lobby import router as lobby_router
from backend.app.modules.games.routers.npc_behaviour import router as npc_behaviour_router
from backend.app.modules.games.routers.proposals import router as proposals_router
from backend.app.modules.games.routers.rollback import router as rollback_router
from backend.app.modules.games.routers.sse import router as sse_router


router = APIRouter()
router.include_router(lobby_router)
router.include_router(proposals_router)
router.include_router(game_state_router)
router.include_router(npc_behaviour_router)
router.include_router(chat_router)
router.include_router(rollback_router)
router.include_router(sse_router)
