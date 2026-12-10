# backend/app/modules/games/routers/proposals.py

"""HTTP API межсессионных предложений изменений листа (ТЗ §6.1, ПР-12)."""

from __future__ import annotations

from uuid import UUID

from fastapi import APIRouter, Response

from backend.app.modules.games.dependencies import ActorId, OperationSession, WRITE_DEPENDENCIES, write_operation
from backend.app.modules.games.schemas.proposals import ProposalCreate, ProposalDecision, ProposalRead
from backend.app.modules.games.services import sheet_proposal_service as service
from backend.app.web.exception_handlers import GameErrorRoute


router = APIRouter(prefix="/games", tags=["game-proposals"], route_class=GameErrorRoute)

NO_STORE = {"Cache-Control": "no-store"}


def _read(proposal) -> ProposalRead:
	return ProposalRead.from_model(proposal)


@router.post(
	"/{game_id}/sheets/{sheet_id}/proposals",
	response_model=ProposalRead,
	status_code=201,
	operation_id="createSheetProposal",
	dependencies=WRITE_DEPENDENCIES,
)
async def create_proposal(
	game_id: UUID,
	sheet_id: UUID,
	data: ProposalCreate,
	actor_id: ActorId,
	session: OperationSession,
	response: Response,
) -> ProposalRead:
	response.headers.update(NO_STORE)
	operation = service.create_proposal(session, game_id, sheet_id, actor_id, data)
	return await write_operation(session, operation, _read)


@router.get("/{game_id}/proposals", response_model=list[ProposalRead], operation_id="listSheetProposals")
async def list_proposals(game_id: UUID, actor_id: ActorId, session: OperationSession, response: Response) -> list[ProposalRead]:
	response.headers.update(NO_STORE)
	proposals = await service.list_proposals(session, game_id, actor_id)
	return [_read(proposal) for proposal in proposals]


@router.get("/{game_id}/proposals/{proposal_id}", response_model=ProposalRead, operation_id="getSheetProposal")
async def get_proposal(game_id: UUID, proposal_id: UUID, actor_id: ActorId, session: OperationSession,
	response: Response) -> ProposalRead:
	response.headers.update(NO_STORE)
	return _read(await service.get_proposal(session, game_id, proposal_id, actor_id))


@router.post("/{game_id}/proposals/{proposal_id}/cancel", status_code=204, operation_id="cancelSheetProposal",
	dependencies=WRITE_DEPENDENCIES)
async def cancel_proposal(game_id: UUID, proposal_id: UUID, actor_id: ActorId, session: OperationSession) -> Response:
	await write_operation(session, service.cancel_proposal(session, game_id, proposal_id, actor_id))
	return Response(status_code=204, headers=NO_STORE)


@router.post("/{game_id}/proposals/{proposal_id}/decision", response_model=ProposalRead,
	operation_id="decideSheetProposal", dependencies=WRITE_DEPENDENCIES)
async def decide_proposal(game_id: UUID, proposal_id: UUID, data: ProposalDecision, actor_id: ActorId,
	session: OperationSession, response: Response) -> ProposalRead:
	response.headers.update(NO_STORE)
	operation = service.decide_proposal(session, game_id, proposal_id, actor_id, data.accepted_attributes)
	return await write_operation(session, operation, _read)
