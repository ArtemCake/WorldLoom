# backend/app/modules/games/services/combat_outcome_service.py

"""Исходы стороны, завершающие бой по правилам (ТЗ §6.4, ПР-17).

Бой завершается вручную либо по правилам при нейтрализации, сдаче или
побеге стороны. Исход заявляет сторона (имя участника или группа очереди),
решает мастер: подтверждение применяет исход и завершает бой, отказ
закрывает исход, отмена возможна заявителем или мастером до решения.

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
    COMBAT_OUTCOME_STATUSES,
    CombatOutcome,
)
from backend.app.modules.games.models.lobby import InitiativeTracker
from backend.app.modules.games.schemas.combat import CombatOutcomeCreate, CombatOutcomeDecision
from backend.app.modules.games.services import game_state_access as access
from backend.app.modules.games.services import initiative_service


def _validate_status(status: str | None) -> str | None:
    if status is None:
        return None

    if status not in COMBAT_OUTCOME_STATUSES:
        raise errors.InvalidGameInput("Неизвестное состояние исхода стороны")

    return status


async def _get_outcome(
    session: AsyncSession,
    session_id: UUID,
    outcome_id: UUID,
    *,
    lock: bool = False,
) -> CombatOutcome:
    statement = (
        select(CombatOutcome)
        .where(CombatOutcome.id == outcome_id, CombatOutcome.session_id == session_id)
        .options(lazyload("*"))
        .execution_options(populate_existing=True)
    )

    if lock:
        statement = statement.with_for_update()

    outcome = (await session.execute(statement)).scalar_one_or_none()

    if outcome is None:
        raise errors.GameNotFound("Исход стороны не найден")

    return outcome


async def _active_tracker(session: AsyncSession, session_id: UUID) -> InitiativeTracker | None:
    tracker = (
        await session.execute(
            select(InitiativeTracker)
            .where(InitiativeTracker.session_id == session_id)
            .options(lazyload("*"))
            .execution_options(populate_existing=True)
        )
    ).scalar_one_or_none()

    if tracker is None or not tracker.is_active:
        return None

    return tracker


async def _pending_outcome(session: AsyncSession, session_id: UUID) -> CombatOutcome | None:
    return (
        await session.execute(
            select(CombatOutcome)
            .where(
                CombatOutcome.session_id == session_id,
                CombatOutcome.status == "pending",
            )
            .options(lazyload("*"))
        )
    ).scalars().first()


def _side_exists(order: list[dict], side_key: str) -> bool:
    """Сторона есть в очереди: совпадает с именем участника или его группой."""
    for item in order:
        if item.get("name") == side_key or item.get("group") == side_key:
            return True

    return False


async def create_outcome(
    session: AsyncSession,
    session_id: UUID,
    actor_id: UUID,
    data: CombatOutcomeCreate,
) -> CombatOutcome:
    """Заявить исход стороны: бой должен идти, сторона — быть в очереди."""
    await access.get_session_context(
        session, session_id, actor_id,
        write=True, require_active=True,
    )

    tracker = await _active_tracker(session, session_id)

    if tracker is None:
        raise errors.GameStateConflict("Завершить бой по правилам можно только во время боя")

    order = tracker.turn_order_json

    if not isinstance(order, list) or any(not isinstance(item, dict) for item in order):
        raise errors.GameStateConflict("Сохранённая очередь ходов некорректна")

    side_key = data.side_key.strip()

    if not side_key:
        raise errors.InvalidGameInput("Укажите сторону исхода")

    if not _side_exists(order, side_key):
        raise errors.InvalidGameInput("Сторона исхода не входит в очередь ходов")

    if await _pending_outcome(session, session_id) is not None:
        raise errors.GameStateConflict("Исход стороны уже ждёт подтверждения мастера")

    outcome = CombatOutcome(
        session_id=session_id,
        side_key=side_key,
        outcome_code=data.outcome_code,
        note=data.note,
        created_by=actor_id,
    )
    session.add(outcome)
    await session.flush()
    return outcome


async def list_outcomes(
    session: AsyncSession,
    session_id: UUID,
    actor_id: UUID,
    status: str | None = None,
) -> list[CombatOutcome]:
    await access.get_session_context(session, session_id, actor_id)
    wanted = _validate_status(status)
    statement = (
        select(CombatOutcome)
        .where(CombatOutcome.session_id == session_id)
        .options(lazyload("*"))
        .order_by(CombatOutcome.created_at, CombatOutcome.id)
    )

    if wanted is not None:
        statement = statement.where(CombatOutcome.status == wanted)

    return list((await session.execute(statement)).scalars().all())


async def get_outcome(
    session: AsyncSession,
    session_id: UUID,
    outcome_id: UUID,
    actor_id: UUID,
) -> CombatOutcome:
    await access.get_session_context(session, session_id, actor_id)
    return await _get_outcome(session, session_id, outcome_id)


async def decide_outcome(
    session: AsyncSession,
    session_id: UUID,
    master_id: UUID,
    outcome_id: UUID,
    data: CombatOutcomeDecision,
) -> CombatOutcome:
    """Решение мастера по исходу стороны.

    Подтверждение применяет исход и завершает бой: очередь ходов снимается,
    неоткрытые окна реакций закрываются. Отказ оставляет бой идущим.
    """
    await access.get_session_context(
        session, session_id, master_id,
        write=True, master_only=True, require_active=True,
    )
    outcome = await _get_outcome(session, session_id, outcome_id, lock=True)

    if outcome.status != "pending":
        raise errors.GameStateConflict("Исход стороны уже обработан")

    if data.accepted:
        if await _active_tracker(session, session_id) is None:
            raise errors.GameStateConflict("Бой уже завершён")

        await initiative_service.end_combat(session, session_id, master_id)
        outcome.status = "applied"
    else:
        outcome.status = "declined"

    outcome.decided_by = master_id
    outcome.decided_at = datetime.now(timezone.utc)
    await session.flush()
    return outcome


async def cancel_outcome(
    session: AsyncSession,
    session_id: UUID,
    actor_id: UUID,
    outcome_id: UUID,
) -> None:
    """Отменить необработанный исход стороны: заявитель или мастер."""
    context = await access.get_session_context(
        session, session_id, actor_id,
        write=True, require_active=True,
    )
    outcome = await _get_outcome(session, session_id, outcome_id, lock=True)

    if outcome.status != "pending":
        raise errors.GameStateConflict("Исход стороны уже обработан")

    if not context.is_master and outcome.created_by != actor_id:
        raise errors.GameAccessDenied("Отменить исход может заявитель или мастер")

    outcome.status = "cancelled"
    outcome.decided_by = actor_id
    outcome.decided_at = datetime.now(timezone.utc)
    await session.flush()
