# backend/app/modules/games/routers/rollback.py

"""HTTP-маршрут отката игровой сессии (ТЗ §8, ПР-24).

Откат выполняет только мастер открытой сессии: игровые реплики удаляются
из игровой истории во всех каналах сессии, реплики пользователей
сохраняются, а в журнале остаётся только факт отката без перечня
отменённых действий. Закрытые сессии не откатываются.
"""

from __future__ import annotations
from uuid import UUID
from fastapi import APIRouter
from sqlalchemy.ext.asyncio import AsyncSession
from backend.app.modules.games.dependencies import (
	ActorId,
	OperationSession,
	WRITE_DEPENDENCIES,
	write_operation,
)
from backend.app.modules.games.models.rollback import GameRollback
from backend.app.modules.games.schemas.rollback import GameRollbackRead, RollbackCreate
from backend.app.modules.games.services import rollback_service
from backend.app.web.exception_handlers import GameErrorRoute


router = APIRouter(prefix="/sessions", tags=["rollback"], route_class=GameErrorRoute)


@router.post("/{session_id}/rollback", response_model=GameRollbackRead,
             operation_id="rollbackSession", dependencies=WRITE_DEPENDENCIES)
async def rollback_session(session_id: UUID, data: RollbackCreate, actor_id: ActorId,
                           session: OperationSession) -> GameRollbackRead:
	fact = await rollback_service.rollback_session(
		session, session_id, actor_id, before_message_id=data.before_message_id
	)

	return await write_operation(session, _fact_result(session, fact))


async def _fact_result(session: AsyncSession, fact: GameRollback) -> GameRollbackRead:
	await session.refresh(fact, attribute_names=["created_at"])
	return GameRollbackRead.model_validate(fact)