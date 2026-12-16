# backend/app/modules/games/routers/npc_behaviour.py

"""HTTP API поведения НПС в игре (ТЗ §6.4, ПР-18).

Настройка и чтение — только для мастера игры. Снимок восприятия содержит
исключительно то, что видит сам НПС: чужие радиусы обзора и полное состояние
игры через него не выдаются.
"""

from __future__ import annotations

from collections.abc import Awaitable
from typing import Any
from uuid import UUID

from fastapi import APIRouter, Response
from fastapi.encoders import jsonable_encoder
from fastapi.responses import JSONResponse
from sqlalchemy.ext.asyncio import AsyncSession

from backend.app.modules.games.dependencies import ActorId, OperationSession, WRITE_DEPENDENCIES, write_operation
from backend.app.modules.games.schemas.npc_behaviour import (NpcBehaviourCreate,
	NpcBehaviourRead, NpcBehaviourUpdate, NpcKnowledgeCreate, NpcKnowledgeRead,
	NpcPerceptionRead, NpcStepRead)
from backend.app.modules.games.services import npc_behaviour_service as service
from backend.app.web.exception_handlers import GameErrorRoute


router = APIRouter(prefix="/games", tags=["game-npc-behaviour"], route_class=GameErrorRoute)

NO_STORE = {"Cache-Control": "no-store"}


async def _behaviour_result(session: AsyncSession, operation: Awaitable[Any]) -> NpcBehaviourRead:
	behaviour = await operation
	await session.refresh(behaviour, attribute_names=["created_at", "updated_at"])
	return NpcBehaviourRead.model_validate(behaviour)


@router.get(
	"/{game_id}/npc-behaviours",
	response_model=list[NpcBehaviourRead],
	operation_id="listNpcBehaviours",
)
async def list_behaviours(game_id: UUID, actor_id: ActorId, session: OperationSession,
	response: Response) -> list[NpcBehaviourRead]:
	response.headers.update(NO_STORE)
	behaviours = await service.list_behaviours(session, game_id, actor_id)
	return [NpcBehaviourRead.model_validate(item) for item in behaviours]


@router.post(
	"/{game_id}/npcs/{npc_id}/behaviour",
	response_model=NpcBehaviourRead,
	status_code=201,
	operation_id="createNpcBehaviour",
	dependencies=WRITE_DEPENDENCIES,
)
async def create_behaviour(game_id: UUID, npc_id: UUID, data: NpcBehaviourCreate, actor_id: ActorId,
	session: OperationSession, response: Response) -> NpcBehaviourRead:
	response.headers.update(NO_STORE)
	operation = service.create_behaviour(session, game_id, npc_id, actor_id, data)
	return await write_operation(session, _behaviour_result(session, operation))


@router.get(
	"/{game_id}/npcs/{npc_id}/behaviour",
	response_model=NpcBehaviourRead,
	operation_id="getNpcBehaviour",
)
async def get_behaviour(game_id: UUID, npc_id: UUID, actor_id: ActorId, session: OperationSession,
	response: Response) -> NpcBehaviourRead:
	response.headers.update(NO_STORE)
	return NpcBehaviourRead.model_validate(await service.get_behaviour(session, game_id, npc_id, actor_id))


@router.patch(
	"/{game_id}/npcs/{npc_id}/behaviour",
	response_model=NpcBehaviourRead,
	operation_id="updateNpcBehaviour",
	dependencies=WRITE_DEPENDENCIES,
)
async def update_behaviour(game_id: UUID, npc_id: UUID, data: NpcBehaviourUpdate, actor_id: ActorId,
	session: OperationSession, response: Response) -> NpcBehaviourRead:
	response.headers.update(NO_STORE)
	operation = service.update_behaviour(session, game_id, npc_id, actor_id, data)
	return await write_operation(session, _behaviour_result(session, operation))


@router.delete(
	"/{game_id}/npcs/{npc_id}/behaviour",
	status_code=204,
	operation_id="deleteNpcBehaviour",
	dependencies=WRITE_DEPENDENCIES,
)
async def delete_behaviour(game_id: UUID, npc_id: UUID, actor_id: ActorId, session: OperationSession,
	response: Response) -> Response:
	response.headers.update(NO_STORE)
	await write_operation(session, service.delete_behaviour(session, game_id, npc_id, actor_id))
	return Response(status_code=204)


@router.get(
	"/{game_id}/npcs/{npc_id}/behaviour/perception",
	response_model=NpcPerceptionRead,
	operation_id="getNpcPerception",
)
async def get_perception(game_id: UUID, npc_id: UUID, actor_id: ActorId, session: OperationSession,
	response: Response) -> NpcPerceptionRead:
	response.headers.update(NO_STORE)
	return await service.read_perception(session, game_id, npc_id, actor_id)


@router.post(
	"/{game_id}/npc-behaviours/step",
	operation_id="stepAutomaticNpcBehaviours",
	dependencies=WRITE_DEPENDENCIES,
)
async def step_automatic(game_id: UUID, actor_id: ActorId, session: OperationSession,
	response: Response) -> JSONResponse:
	"""Шаг всех автоматических НПС игры: событие раунда без ручного обхода."""
	response.headers.update(NO_STORE)
	steps = await write_operation(session, service.step_automatic(session, game_id, actor_id))
	return JSONResponse(content=jsonable_encoder({"steps": steps}), headers=dict(NO_STORE))


@router.get(
	"/{game_id}/npcs/{npc_id}/behaviour/knowledge",
	response_model=list[NpcKnowledgeRead],
	operation_id="listNpcKnowledge",
)
async def list_knowledge(game_id: UUID, npc_id: UUID, actor_id: ActorId, session: OperationSession,
	response: Response) -> list[NpcKnowledgeRead]:
	response.headers.update(NO_STORE)
	items = await service.list_knowledge(session, game_id, npc_id, actor_id)
	return [NpcKnowledgeRead.model_validate(item) for item in items]


@router.post(
	"/{game_id}/npcs/{npc_id}/behaviour/knowledge",
	response_model=NpcKnowledgeRead,
	status_code=201,
	operation_id="addNpcKnowledge",
	dependencies=WRITE_DEPENDENCIES,
)
async def add_knowledge(game_id: UUID, npc_id: UUID, data: NpcKnowledgeCreate, actor_id: ActorId,
	session: OperationSession, response: Response) -> NpcKnowledgeRead:
	response.headers.update(NO_STORE)

	async def operation() -> NpcKnowledgeRead:
		knowledge = await service.add_knowledge(session, game_id, npc_id, actor_id, data)
		return NpcKnowledgeRead.model_validate(knowledge)

	return await write_operation(session, operation())


@router.delete(
	"/{game_id}/npcs/{npc_id}/behaviour/knowledge/{knowledge_id}",
	status_code=204,
	operation_id="deleteNpcKnowledge",
	dependencies=WRITE_DEPENDENCIES,
)
async def delete_knowledge(game_id: UUID, npc_id: UUID, knowledge_id: UUID, actor_id: ActorId,
	session: OperationSession, response: Response) -> Response:
	response.headers.update(NO_STORE)
	await write_operation(session, service.delete_knowledge(session, game_id, npc_id, knowledge_id, actor_id))
	return Response(status_code=204)


@router.post(
	"/{game_id}/npcs/{npc_id}/behaviour/step",
	operation_id="stepNpcBehaviour",
	dependencies=WRITE_DEPENDENCIES,
)
async def step_behaviour(game_id: UUID, npc_id: UUID, actor_id: ActorId, session: OperationSession,
	response: Response) -> JSONResponse:
	"""Шаг автоматики: решение и снимок собственного восприятия НПС."""
	response.headers.update(NO_STORE)
	result = await write_operation(session, service.step_behaviour(session, game_id, npc_id, actor_id))
	return JSONResponse(
		content=jsonable_encoder(NpcStepRead.model_validate(result)),
		headers=dict(NO_STORE),
	)
