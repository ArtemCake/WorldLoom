# backend/app/modules/games/routers/game_state.py

"""HTTP-маршруты токенов, ручной очереди и бросков игрового стола."""

from __future__ import annotations
from collections.abc import Awaitable
from typing import Annotated, Any
from uuid import UUID
from fastapi import APIRouter, Body, Query, Response
from fastapi.encoders import jsonable_encoder
from fastapi.responses import JSONResponse
from pydantic import JsonValue
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from backend.app.modules.games.dependencies import ActorId, OperationSession, WRITE_DEPENDENCIES, write_operation
from backend.app.modules.games.models.lobby import Session as GameSession
from backend.app.modules.games.schemas.combat import (CombatantAdd, CombatEventCreate, CombatEventDecision,
        CombatOutcomeCreate, CombatOutcomeDecision,
        OrderMode, OrderSort, ReactionConditionUpdate, ReactionDecision, ReactionWindowCreate, TurnOrderReplace)
from backend.app.modules.games.schemas.dice import DiceRollIn, DiceRollRead, GameCheckIn
from backend.app.modules.games.schemas.game_state import (
	TokenCreate, TokenMove, TokenRead, TokenUpdate, TurnOrderCreate,
)
from backend.app.modules.games.services import (check_service, combat_event_service, combat_outcome_service,
        dice_service, initiative_service, npc_behaviour_service, reaction_service, token_service)
from backend.app.modules.games.services.initiative_service import _public_entry
from backend.app.modules.games.services.event_bus import event_bus
from backend.app.web.exception_handlers import GameErrorRoute


router = APIRouter(prefix="/sessions", tags=["game_state"], route_class=GameErrorRoute)
Combatants = Annotated[list[dict[str, JsonValue]], Body(min_length=1, max_length=1000)]

async def _publish_session_event(session: AsyncSession, session_id: UUID, event_type: str, action: str) -> None:
	"""Опубликовать событие игрового стола подписчикам SSE игры.

	Вызывается после фиксации операции: подписчики получают уведомление
	об изменении и перезагружают свои панели. Сессия уже не найдена —
	событие пропускается: операция завершена, уведомление не обязательно.
	"""
	game_id = (await session.execute(
		select(GameSession.game_id).where(GameSession.id == session_id)
	)).scalar_one_or_none()

	if game_id is None:
		return

	await event_bus.publish(game_id, event_type, {"session_id": str(session_id), "action": action})

async def _token_result(session: AsyncSession, operation: Awaitable[Any]) -> TokenRead:
	token = await operation
	await session.refresh(token, attribute_names=["created_at", "updated_at"])
	return TokenRead.model_validate(token)

async def _roll_result(session: AsyncSession, operation: Awaitable[Any]) -> DiceRollRead:
	dice_roll = await operation
	await session.refresh(dice_roll, attribute_names=["created_at"])
	return DiceRollRead.model_validate(dice_roll)

def _tracker_response(tracker: Any) -> JSONResponse:
	content = {
		"session_id": tracker.session_id,
		"turn_order": tracker.turn_order_json,
		"order_mode": tracker.order_mode,
		"current_index": tracker.current_index,
		"round_number": tracker.round_number,
	}
	return JSONResponse(content=jsonable_encoder(content), headers={"Cache-Control": "no-store"})

def _reaction_response(window: Any) -> JSONResponse:
        content = {
                "id": window.id,
                "session_id": window.session_id,
                "reactor": window.reactor,
                "trigger": window.trigger,
                "mode": window.mode,
                "status": window.status,
                "decision": window.decision,
                "created_by": window.created_by,
                "decided_by": window.decided_by,
                "decided_at": window.decided_at,
                "created_at": window.created_at,
                "updated_at": window.updated_at,
        }
        return JSONResponse(content=jsonable_encoder(content), headers={"Cache-Control": "no-store"})

def _event_content(event: Any) -> dict:
        return {
                "id": event.id,
                "session_id": event.session_id,
                "event_code": event.event_code,
                "note": event.note,
                "proposed_order": event.proposed_order,
                "order_mode": event.order_mode,
                "order_sort": event.order_sort,
                "round_duration_seconds": event.round_duration_seconds,
                "status": event.status,
                "created_by": event.created_by,
                "decided_by": event.decided_by,
                "decided_at": event.decided_at,
                "created_at": event.created_at,
                "updated_at": event.updated_at,
        }

def _event_response(event: Any) -> JSONResponse:
        return JSONResponse(content=jsonable_encoder(_event_content(event)), headers={"Cache-Control": "no-store"})

def _outcome_content(outcome: Any) -> dict:
        return {
                "id": outcome.id,
                "session_id": outcome.session_id,
                "side_key": outcome.side_key,
                "outcome_code": outcome.outcome_code,
                "note": outcome.note,
                "status": outcome.status,
                "created_by": outcome.created_by,
                "decided_by": outcome.decided_by,
                "decided_at": outcome.decided_at,
                "created_at": outcome.created_at,
                "updated_at": outcome.updated_at,
        }

def _outcome_response(outcome: Any) -> JSONResponse:
        return JSONResponse(content=jsonable_encoder(_outcome_content(outcome)), headers={"Cache-Control": "no-store"})

@router.post("/tokens", response_model=TokenRead, status_code=201, operation_id="createToken", dependencies=WRITE_DEPENDENCIES)
async def create_token(data: TokenCreate, actor_id: ActorId, session: OperationSession) -> TokenRead:
	operation = token_service.create_token(session, actor_id, data)
	result = await write_operation(session, _token_result(session, operation))
	await _publish_session_event(session, data.session_id, "map.token_moved", "created")
	return result

@router.get("/{session_id}/tokens", response_model=list[TokenRead], operation_id="listTokens")
async def list_tokens(session_id: UUID, actor_id: ActorId, session: OperationSession) -> list[TokenRead]:
	tokens = await token_service.list_tokens_for_session(session, session_id, actor_id)
	return [TokenRead.model_validate(token) for token in tokens]

@router.patch("/tokens/{token_id}", response_model=TokenRead, operation_id="updateToken", dependencies=WRITE_DEPENDENCIES)
async def update_token(token_id: UUID, data: TokenUpdate, actor_id: ActorId, session: OperationSession) -> TokenRead:
	operation = token_service.update_token(session, token_id, actor_id, data)
	result = await write_operation(session, _token_result(session, operation))
	await _publish_session_event(session, result.session_id, "map.token_moved", "updated")
	return result

@router.post("/tokens/{token_id}/move", response_model=TokenRead, operation_id="moveToken", dependencies=WRITE_DEPENDENCIES)
async def move_token(token_id: UUID, data: TokenMove, actor_id: ActorId, session: OperationSession) -> TokenRead:
	operation = token_service.move_token(session, token_id, actor_id, data)
	result = await write_operation(session, _token_result(session, operation))
	await _publish_session_event(session, result.session_id, "map.token_moved", "moved")
	return result

@router.delete("/tokens/{token_id}", status_code=204, operation_id="deleteToken", dependencies=WRITE_DEPENDENCIES)
async def delete_token(token_id: UUID, actor_id: ActorId, session: OperationSession) -> Response:
	session_id = await write_operation(session, token_service.delete_token(session, token_id, actor_id))
	await _publish_session_event(session, session_id, "map.token_moved", "deleted")
	return Response(status_code=204)

@router.get("/{session_id}/combat", operation_id="getCombatState")
async def get_combat_state(session_id: UUID, actor_id: ActorId, session: OperationSession) -> JSONResponse:
	content = await initiative_service.get_combat_state(session, session_id, actor_id)
	return JSONResponse(content=jsonable_encoder(content), headers={"Cache-Control": "no-store"})

@router.post("/{session_id}/combat", status_code=201, dependencies=WRITE_DEPENDENCIES,
	operation_id="startCombat")
async def start_combat(session_id: UUID, combatants: TurnOrderCreate, master_id: ActorId, response: Response,
                session: OperationSession,
                order_mode: OrderMode = Query(default="sequential"),
                round_duration_seconds: int | None = Query(default=None, ge=1, le=86400),
            order_sort: OrderSort = Query(default="manual"),
            roll_initiative: bool = Query(default=False),
            initiative_modifier: str | None = Query(default=None, max_length=60)) -> JSONResponse:
	"""Запустить бой: порядок задаёт мастер или его рассчитывает сервер.

	``order_sort=manual`` сохраняет перечисление мастера как есть,
	``order_sort=initiative`` сортирует участников по убыванию инициативы
	(ТЗ §6.4). При ``roll_initiative=true`` сервер бросает инициативу
	участников с игровыми листами по закреплённой публикации правил
	(ТЗ §6.4, §10): кубики считает общее вычислительное ядро, а
	``initiative_modifier`` — ссылка показателя профиля (``attribute.код``
	или ``stat.код``), которая складывается с броском. Длительность раунда
	задаётся правилами этой игры, а не общей константой; без параметра
	раунд идёт без срока и мастер указывает его позже.
	"""
	def _tracker_response(tracker):
		return {"session_id": tracker.session_id, "order_mode": tracker.order_mode,
			"turn_order": [_public_entry(item) for item in tracker.turn_order_json],
			"current_index": tracker.current_index, "round_number": tracker.round_number,
			"round_duration_seconds": tracker.round_duration_seconds, "pending_reaction": None}

	result = await write_operation(session, initiative_service.start_combat(session, session_id, master_id,
                combatants.entries, order_mode, round_duration_seconds, order_sort,
                roll_initiative, initiative_modifier), _tracker_response)
	await _publish_session_event(session, session_id, "combat.state_changed", "started")
	return result

@router.get("/{session_id}/combat/events", operation_id="listCombatEvents")
async def list_combat_events(session_id: UUID, actor_id: ActorId, session: OperationSession,
                status: str | None = Query(default=None, max_length=20)) -> JSONResponse:
        """События правил этой сессии: нападение, провал скрытности и их решения."""
        events = await combat_event_service.list_events(session, session_id, actor_id, status)
        content = [_event_content(event) for event in events]
        return JSONResponse(content=jsonable_encoder(content), headers={"Cache-Control": "no-store"})

@router.post("/{session_id}/combat/events", status_code=201, operation_id="createCombatEvent",
                dependencies=WRITE_DEPENDENCIES)
async def create_combat_event(session_id: UUID, data: CombatEventCreate, actor_id: ActorId,
                session: OperationSession) -> JSONResponse:
        """Заявить событие правил (ТЗ §6.4): бой начнёт мастер после подтверждения состава."""
        operation = combat_event_service.create_event(session, session_id, actor_id, data)
        response = await write_operation(session, operation, _event_response)
        response.status_code = 201
        await _publish_session_event(session, session_id, "combat.state_changed", "event_created")
        return response

@router.get("/{session_id}/combat/events/{event_id}", operation_id="getCombatEvent")
async def get_combat_event(session_id: UUID, event_id: UUID, actor_id: ActorId,
                session: OperationSession) -> JSONResponse:
        event = await combat_event_service.get_event(session, session_id, event_id, actor_id)
        return JSONResponse(content=jsonable_encoder(_event_content(event)), headers={"Cache-Control": "no-store"})

@router.post("/{session_id}/combat/events/{event_id}/decision", operation_id="decideCombatEvent",
                dependencies=WRITE_DEPENDENCIES)
async def decide_combat_event(session_id: UUID, event_id: UUID, data: CombatEventDecision, actor_id: ActorId,
                session: OperationSession) -> JSONResponse:
        """Мастер подтверждает состав и запускает бой по событию правил или отклоняет его."""
        operation = combat_event_service.decide_event(session, session_id, actor_id, event_id, data)
        response = await write_operation(session, operation, _event_response)
        await _publish_session_event(session, session_id, "combat.state_changed", "event_decided")
        return response

@router.post("/{session_id}/combat/events/{event_id}/cancel", status_code=204,
                operation_id="cancelCombatEvent", dependencies=WRITE_DEPENDENCIES)
async def cancel_combat_event(session_id: UUID, event_id: UUID, actor_id: ActorId,
                session: OperationSession) -> Response:
        await write_operation(session, combat_event_service.cancel_event(session, session_id, actor_id, event_id))
        await _publish_session_event(session, session_id, "combat.state_changed", "event_canceled")
        return Response(status_code=204)

@router.get("/{session_id}/combat/outcomes", operation_id="listCombatOutcomes")
async def list_combat_outcomes(session_id: UUID, actor_id: ActorId, session: OperationSession,
                status: str | None = Query(default=None, max_length=20)) -> JSONResponse:
        """Исходы сторон этой сессии: нейтрализация, сдача, побег и их решения."""
        outcomes = await combat_outcome_service.list_outcomes(session, session_id, actor_id, status)
        content = [_outcome_content(outcome) for outcome in outcomes]
        return JSONResponse(content=jsonable_encoder(content), headers={"Cache-Control": "no-store"})

@router.post("/{session_id}/combat/outcomes", status_code=201, operation_id="createCombatOutcome",
                dependencies=WRITE_DEPENDENCIES)
async def create_combat_outcome(session_id: UUID, data: CombatOutcomeCreate, actor_id: ActorId,
                session: OperationSession) -> JSONResponse:
        """Заявить исход стороны (ТЗ §6.4): мастер подтверждает и завершает бой."""
        operation = combat_outcome_service.create_outcome(session, session_id, actor_id, data)
        response = await write_operation(session, operation, _outcome_response)
        response.status_code = 201
        await _publish_session_event(session, session_id, "combat.state_changed", "outcome_created")
        return response

@router.get("/{session_id}/combat/outcomes/{outcome_id}", operation_id="getCombatOutcome")
async def get_combat_outcome(session_id: UUID, outcome_id: UUID, actor_id: ActorId,
                session: OperationSession) -> JSONResponse:
        outcome = await combat_outcome_service.get_outcome(session, session_id, outcome_id, actor_id)
        return JSONResponse(content=jsonable_encoder(_outcome_content(outcome)),
                headers={"Cache-Control": "no-store"})

@router.post("/{session_id}/combat/outcomes/{outcome_id}/decision", operation_id="decideCombatOutcome",
                dependencies=WRITE_DEPENDENCIES)
async def decide_combat_outcome(session_id: UUID, outcome_id: UUID, data: CombatOutcomeDecision,
                actor_id: ActorId, session: OperationSession) -> JSONResponse:
        """Мастер применяет исход стороны и завершает бой или отклоняет исход."""
        operation = combat_outcome_service.decide_outcome(session, session_id, actor_id, outcome_id, data)
        response = await write_operation(session, operation, _outcome_response)
        await _publish_session_event(session, session_id, "combat.state_changed", "outcome_decided")
        return response

@router.post("/{session_id}/combat/outcomes/{outcome_id}/cancel", status_code=204,
                operation_id="cancelCombatOutcome", dependencies=WRITE_DEPENDENCIES)
async def cancel_combat_outcome(session_id: UUID, outcome_id: UUID, actor_id: ActorId,
                session: OperationSession) -> Response:
        await write_operation(session, combat_outcome_service.cancel_outcome(session, session_id, actor_id, outcome_id))
        await _publish_session_event(session, session_id, "combat.state_changed", "outcome_canceled")
        return Response(status_code=204)

@router.patch("/{session_id}/combat/round-duration", dependencies=WRITE_DEPENDENCIES,
	operation_id="setCombatRoundDuration")
async def set_round_duration(session_id: UUID, duration: RoundDurationIn, master_id: ActorId,
		response: Response, session: OperationSession) -> JSONResponse:
	"""Скорректировать длительность раунда вручную (ТЗ §6.4)."""
	def _tracker_response(tracker):
		return {"session_id": tracker.session_id, "order_mode": tracker.order_mode,
			"turn_order": [_public_entry(item) for item in tracker.turn_order_json],
			"current_index": tracker.current_index, "round_number": tracker.round_number,
			"round_duration_seconds": tracker.round_duration_seconds, "pending_reaction": None}

	result = await write_operation(session,
		initiative_service.set_round_duration(session, session_id, master_id, duration.seconds),
		_tracker_response)
	await _publish_session_event(session, session_id, "combat.state_changed", "round_duration_changed")
	return result

@router.post("/{session_id}/combat/next-turn", dependencies=WRITE_DEPENDENCIES, operation_id="nextTurn")
async def next_turn(session_id: UUID, actor_id: ActorId, session: OperationSession) -> JSONResponse:
	async def operation():
		tracker = await initiative_service.next_turn(session, session_id, actor_id)
		# Событие раунда двигает автоматических НПС: шаг идёт в той же
		# транзакции, поэтому смена хода и решения НПС фиксируются вместе.
		await npc_behaviour_service.step_automatic_for_session(session, session_id, actor_id)
		return tracker

	result = await write_operation(session, operation(), _tracker_response)
	await _publish_session_event(session, session_id, "combat.state_changed", "turn_advanced")
	return result

@router.post("/{session_id}/combat/combatants", operation_id="addCombatant", dependencies=WRITE_DEPENDENCIES)
async def add_combatant(session_id: UUID, data: CombatantAdd, actor_id: ActorId, session: OperationSession) -> JSONResponse:
	operation = initiative_service.add_combatant(session, session_id, actor_id, data.entry, data.position)
	result = await write_operation(session, operation, _tracker_response)
	await _publish_session_event(session, session_id, "combat.state_changed", "combatant_added")
	return result

@router.put("/{session_id}/combat/order", operation_id="replaceTurnOrder", dependencies=WRITE_DEPENDENCIES)
async def replace_turn_order(session_id: UUID, data: TurnOrderReplace, actor_id: ActorId,
		session: OperationSession) -> JSONResponse:
	operation = initiative_service.replace_order(session, session_id, actor_id, data.entries)
	result = await write_operation(session, operation, _tracker_response)
	await _publish_session_event(session, session_id, "combat.state_changed", "order_replaced")
	return result

@router.get("/{session_id}/reactions", operation_id="listReactions")
async def list_reactions(session_id: UUID, actor_id: ActorId, session: OperationSession,
		status: str | None = Query(default=None, max_length=20)) -> JSONResponse:
	windows = await reaction_service.list_reactions(session, session_id, actor_id, status)
	content = [
		{
			"id": window.id,
			"session_id": window.session_id,
			"reactor": window.reactor,
			"trigger": window.trigger,
			"mode": window.mode,
			"status": window.status,
			"decision": window.decision,
			"created_by": window.created_by,
			"decided_by": window.decided_by,
			"decided_at": window.decided_at,
			"created_at": window.created_at,
			"updated_at": window.updated_at,
		}
		for window in windows
	]
	return JSONResponse(content=jsonable_encoder(content), headers={"Cache-Control": "no-store"})

@router.post("/{session_id}/reactions", operation_id="openReaction", status_code=201, dependencies=WRITE_DEPENDENCIES)
async def open_reaction(session_id: UUID, data: ReactionWindowCreate, actor_id: ActorId,
		session: OperationSession) -> JSONResponse:
	operation = reaction_service.open_reaction(session, session_id, actor_id, data)
	response = await write_operation(session, operation, _reaction_response)
	response.status_code = 201
	await _publish_session_event(session, session_id, "combat.state_changed", "reaction_opened")
	return response

@router.post("/{session_id}/reactions/{window_id}/decision", operation_id="decideReaction",
		dependencies=WRITE_DEPENDENCIES)
async def decide_reaction(session_id: UUID, window_id: UUID, data: ReactionDecision, actor_id: ActorId,
		session: OperationSession) -> JSONResponse:
	operation = reaction_service.decide_reaction(session, session_id, actor_id, window_id, data)
	response = await write_operation(session, operation, _reaction_response)
	await _publish_session_event(session, session_id, "combat.state_changed", "reaction_decided")
	return response

@router.patch("/{session_id}/reactions/{window_id}", operation_id="updateReactionCondition",
		dependencies=WRITE_DEPENDENCIES)
async def update_reaction_condition(session_id: UUID, window_id: UUID, data: ReactionConditionUpdate,
		actor_id: ActorId, session: OperationSession) -> JSONResponse:
	operation = reaction_service.update_pending_reaction(session, session_id, actor_id, window_id, data)
	return await write_operation(session, operation, _reaction_response)

@router.post("/{session_id}/combat/end", status_code=204, operation_id="endCombat", dependencies=WRITE_DEPENDENCIES)
async def end_combat(session_id: UUID, actor_id: ActorId, session: OperationSession) -> Response:
	await write_operation(session, initiative_service.end_combat(session, session_id, actor_id))
	await _publish_session_event(session, session_id, "combat.state_changed", "ended")
	return Response(status_code=204)

@router.post("/{session_id}/roll", response_model=DiceRollRead, status_code=201, operation_id="rollDice", dependencies=WRITE_DEPENDENCIES)
async def roll_dice(session_id: UUID, data: DiceRollIn, actor_id: ActorId, session: OperationSession, party_id: UUID | None = None) -> DiceRollRead:
	operation = dice_service.roll_dice(session, session_id, actor_id, party_id, data)
	return await write_operation(session, _roll_result(session, operation))

@router.get("/{session_id}/rolls", response_model=list[DiceRollRead], operation_id="listRolls")
async def list_rolls(session_id: UUID, actor_id: ActorId, session: OperationSession, limit: int = Query(default=100, ge=1, le=500),
		offset: int = Query(default=0, ge=0, le=1_000_000)) -> list[DiceRollRead]:
	rolls = await dice_service.list_session_rolls(session, session_id, actor_id, limit=limit, offset=offset)
	return [DiceRollRead.model_validate(item) for item in rolls]

@router.post("/{session_id}/check", response_model=DiceRollRead, status_code=201, operation_id="rollCheck", dependencies=WRITE_DEPENDENCIES)
async def roll_check(session_id: UUID, data: GameCheckIn, actor_id: ActorId, session: OperationSession) -> DiceRollRead:
	"""Проверка по правилам игры: бросок и модификатор считает общее ядро."""
	operation = check_service.roll_check(session, session_id, actor_id, data)
	return await write_operation(session, _roll_result(session, operation))