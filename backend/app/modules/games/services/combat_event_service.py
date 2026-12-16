# backend/app/modules/games/services/combat_event_service.py

"""События правил, запускающие бой (ТЗ §6.4, ПР-17).

Бой запускает мастер либо событие правил, включая нападение или обнаружение
после провала скрытности; состав подтверждает мастер. Событие фиксирует
причину и может предложить состав, а очередь ходов создаётся только после
решения мастера: подтверждение запускает бой, отказ закрывает событие.

Выполняет flush, но не commit и не rollback.
"""

from __future__ import annotations
from datetime import datetime, timezone
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import lazyload

from backend.app.modules.games import errors
from backend.app.modules.games.models.combat import (
    COMBAT_EVENT_STATUSES,
    CombatEvent,
)
from backend.app.modules.games.models.lobby import InitiativeTracker
from backend.app.modules.games.schemas.combat import CombatEventCreate, CombatEventDecision
from backend.app.modules.games.services import game_state_access as access
from backend.app.modules.games.services import initiative_service


def _validate_status(status: str | None) -> str | None:
    if status is None:
        return None

    if status not in COMBAT_EVENT_STATUSES:
        raise errors.InvalidGameInput("Неизвестное состояние события правил")

    return status


async def _get_event(
    session: AsyncSession,
    session_id: UUID,
    event_id: UUID,
    *,
    lock: bool = False,
) -> CombatEvent:
    statement = (
        select(CombatEvent)
        .where(CombatEvent.id == event_id, CombatEvent.session_id == session_id)
        .options(lazyload("*"))
        .execution_options(populate_existing=True)
    )

    if lock:
        statement = statement.with_for_update()

    event = (await session.execute(statement)).scalar_one_or_none()

    if event is None:
        raise errors.GameNotFound("Событие правил не найдено")

    return event


async def _has_tracker(session: AsyncSession, session_id: UUID) -> bool:
    tracker_id = (
        await session.execute(
            select(InitiativeTracker.session_id).where(InitiativeTracker.session_id == session_id)
        )
    ).scalar_one_or_none()
    return tracker_id is not None


async def _pending_event(session: AsyncSession, session_id: UUID) -> CombatEvent | None:
    return (
        await session.execute(
            select(CombatEvent)
            .where(
                CombatEvent.session_id == session_id,
                CombatEvent.status == "pending",
            )
            .options(lazyload("*"))
        )
    ).scalars().first()


async def create_event(
    session: AsyncSession,
    session_id: UUID,
    actor_id: UUID,
    data: CombatEventCreate,
) -> CombatEvent:
    """Заявить событие правил, запускающее бой.

    Заявить событие может мастер или участник игры. Событие не начинает бой
    само: состав подтверждает мастер.
    """
    await access.get_session_context(
        session, session_id, actor_id,
        write=True, require_active=True,
    )

    if await _has_tracker(session, session_id):
        raise errors.GameStateConflict("В этой сессии уже идёт бой")

    if await _pending_event(session, session_id) is not None:
        raise errors.GameStateConflict("Событие правил уже ждёт подтверждения мастера")

    event = CombatEvent(
        session_id=session_id,
        event_code=data.event_code,
        note=data.note,
        proposed_order=data.proposed_order,
        order_mode=data.order_mode,
        order_sort=data.order_sort,
        round_duration_seconds=data.round_duration_seconds,
        created_by=actor_id,
    )
    session.add(event)
    await session.flush()
    return event


async def list_events(
    session: AsyncSession,
    session_id: UUID,
    actor_id: UUID,
    status: str | None = None,
) -> list[CombatEvent]:
    await access.get_session_context(session, session_id, actor_id)
    wanted = _validate_status(status)
    statement = (
        select(CombatEvent)
        .where(CombatEvent.session_id == session_id)
        .options(lazyload("*"))
        .order_by(CombatEvent.created_at, CombatEvent.id)
    )

    if wanted is not None:
        statement = statement.where(CombatEvent.status == wanted)

    return list((await session.execute(statement)).scalars().all())


async def get_event(
    session: AsyncSession,
    session_id: UUID,
    event_id: UUID,
    actor_id: UUID,
) -> CombatEvent:
    await access.get_session_context(session, session_id, actor_id)
    return await _get_event(session, session_id, event_id)


async def decide_event(
    session: AsyncSession,
    session_id: UUID,
    master_id: UUID,
    event_id: UUID,
    data: CombatEventDecision,
) -> CombatEvent:
    """Решение мастера по событию правил.

    Подтверждение подтверждает состав боя: переданный мастером состав важнее
    предложенного событием, а без него берётся предложенный. Подтверждённое
    событие запускает очередь ходов через ``initiative_service.start_combat``.
    """
    await access.get_session_context(
        session, session_id, master_id,
        write=True, master_only=True, require_active=True,
    )
    event = await _get_event(session, session_id, event_id, lock=True)

    if event.status != "pending":
        raise errors.GameStateConflict("Событие правил уже обработано")

    if data.accepted:
        combatants = data.combatants if data.combatants is not None else event.proposed_order

        if not combatants:
            raise errors.InvalidGameInput("Состав боя подтверждает мастер: передайте участников")

        order_mode = data.order_mode if data.order_mode is not None else event.order_mode
        order_sort = data.order_sort if data.order_sort is not None else event.order_sort
        round_duration_seconds = (
            data.round_duration_seconds
            if data.round_duration_seconds is not None
            else event.round_duration_seconds
        )
        await initiative_service.start_combat(
            session,
            session_id,
            master_id,
            combatants,
            order_mode,
            round_duration_seconds,
            order_sort,
        )
        event.status = "started"
    else:
        event.status = "declined"

    event.decided_by = master_id
    event.decided_at = datetime.now(timezone.utc)
    await session.flush()
    return event


async def cancel_event(
    session: AsyncSession,
    session_id: UUID,
    actor_id: UUID,
    event_id: UUID,
) -> None:
    """Отменить необработанное событие правил: заявитель или мастер."""
    context = await access.get_session_context(
        session, session_id, actor_id,
        write=True, require_active=True,
    )
    event = await _get_event(session, session_id, event_id, lock=True)

    if event.status != "pending":
        raise errors.GameStateConflict("Событие правил уже обработано")

    if not context.is_master and event.created_by != actor_id:
        raise errors.GameAccessDenied("Отменить событие может заявитель или мастер")

    event.status = "cancelled"
    event.decided_by = actor_id
    event.decided_at = datetime.now(timezone.utc)
    await session.flush()
