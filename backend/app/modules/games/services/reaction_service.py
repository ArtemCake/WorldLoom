# backend/app/modules/games/services/reaction_service.py

"""Окна реакций боя (ТЗ §6.4, ПР-17).

Реакция приостанавливает действие до решения. Ручная подача открывает
pending-окно и блокирует продвижение очереди; автоматическая подача
закрывается готовым решением сразу. Мастер может отменить неоткрытое окно
вместе с завершением боя — тогда действие не остаётся приостановленным.

Выполняет flush, но не commit и не rollback.
"""

from __future__ import annotations
from datetime import datetime, timezone
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import lazyload

from backend.app.modules.games import errors
from backend.app.modules.games.models.combat import CombatReactionWindow, REACTION_STATUSES
from backend.app.modules.games.models.lobby import InitiativeTracker
from backend.app.modules.games.schemas.combat import (
    ReactionConditionUpdate,
    ReactionDecision,
    ReactionWindowCreate,
)
from backend.app.modules.games.services import game_state_access as access


def _validate_status(status: str | None) -> str | None:
    if status is None:
        return None

    if status not in REACTION_STATUSES:
        raise errors.InvalidGameInput("Неизвестное состояние окна реакции")

    return status


async def _get_active_tracker(session: AsyncSession, session_id: UUID) -> InitiativeTracker | None:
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


async def _get_window(session: AsyncSession, window_id: UUID, *, lock: bool = False) -> CombatReactionWindow:
    statement = (
        select(CombatReactionWindow)
        .where(CombatReactionWindow.id == window_id)
        .options(lazyload("*"))
        .execution_options(populate_existing=True)
    )

    if lock:
        statement = statement.with_for_update()

    window = (await session.execute(statement)).scalar_one_or_none()

    if window is None:
        raise errors.GameNotFound("Окно реакции не найдено")

    return window


async def pending_window(session: AsyncSession, session_id: UUID) -> CombatReactionWindow | None:
    """Неоткрытое окно, приостанавливающее действие, или None."""
    return (
        await session.execute(
            select(CombatReactionWindow)
            .where(
                CombatReactionWindow.session_id == session_id,
                CombatReactionWindow.status == "pending",
            )
            .options(lazyload("*"))
        )
    ).scalars().first()


async def open_reaction(
    session: AsyncSession,
    session_id: UUID,
    actor_id: UUID,
    data: ReactionWindowCreate,
) -> CombatReactionWindow:
    await access.get_session_context(
        session, session_id, actor_id,
        write=True, master_only=True, require_active=True,
    )

    tracker = await _get_active_tracker(session, session_id)

    if tracker is None:
        raise errors.GameStateConflict("Реакция возможна только во время боя")

    order = tracker.turn_order_json

    if not isinstance(order, list) or any(not isinstance(item, dict) for item in order):
        raise errors.GameStateConflict("Сохранённая очередь ходов некорректна")

    names = {item.get("name") for item in order}

    if data.reactor not in names:
        raise errors.InvalidGameInput("Участник реакции не входит в очередь ходов")

    window = CombatReactionWindow(
        session_id=session_id,
        reactor=data.reactor,
        trigger=data.trigger,
        mode=data.mode,
        created_by=actor_id,
    )

    if data.mode == "automatic":
        # Автоматическая подача не приостанавливает действие.
        window.status = "resolved"
        window.decision = data.decision
        window.decided_by = actor_id
        window.decided_at = datetime.now(timezone.utc)
    else:
        existing = await pending_window(session, session_id)

        if existing is not None:
            raise errors.GameStateConflict("Действие уже приостановлено ожиданием реакции")

        window.status = "pending"

    session.add(window)
    await session.flush()
    return window


async def list_reactions(
    session: AsyncSession,
    session_id: UUID,
    actor_id: UUID,
    status: str | None = None,
) -> list[CombatReactionWindow]:
    await access.get_session_context(
        session, session_id, actor_id,
        write=False, master_only=True,
    )
    wanted = _validate_status(status)
    statement = (
        select(CombatReactionWindow)
        .where(CombatReactionWindow.session_id == session_id)
        .options(lazyload("*"))
        .order_by(CombatReactionWindow.created_at, CombatReactionWindow.id)
    )

    if wanted is not None:
        statement = statement.where(CombatReactionWindow.status == wanted)

    return list((await session.execute(statement)).scalars().all())


async def decide_reaction(
    session: AsyncSession,
    session_id: UUID,
    actor_id: UUID,
    window_id: UUID,
    data: ReactionDecision,
) -> CombatReactionWindow:
    await access.get_session_context(
        session, session_id, actor_id,
        write=True, master_only=True, require_active=True,
    )
    window = await _get_window(session, window_id, lock=True)

    if window.session_id != session_id:
        raise errors.GameNotFound("Окно реакции не найдено")

    if window.status != "pending":
        raise errors.GameStateConflict("Окно реакции уже закрыто")

    window.status = "resolved" if data.accepted else "declined"
    window.decision = data.decision
    window.decided_by = actor_id
    window.decided_at = datetime.now(timezone.utc)
    await session.flush()
    return window


async def update_pending_reaction(
    session: AsyncSession,
    session_id: UUID,
    actor_id: UUID,
    window_id: UUID,
    data: ReactionConditionUpdate,
) -> CombatReactionWindow:
    """Смена действующего условия открытого окна реакции (ТЗ §15.2, ПР-52).

    Мастер меняет триггер, вызвавший реакцию, пока окно остаётся открытым:
    действие по-прежнему приостановлено до решения. Смена условия не создаёт
    нового окна и не затрагивает решение — повторная доставка команды не
    приводит к двойному расходу.
    """
    await access.get_session_context(
        session, session_id, actor_id,
        write=True, master_only=True, require_active=True,
    )
    window = await _get_window(session, window_id, lock=True)

    if window.session_id != session_id:
        raise errors.GameNotFound("Окно реакции не найдено")

    if window.status != "pending":
        raise errors.GameStateConflict("Условия можно менять только у открытого окна реакции")

    window.trigger = data.trigger
    await session.flush()
    return window


async def cancel_pending(
    session: AsyncSession,
    session_id: UUID,
    actor_id: UUID,
) -> int:
    """Закрыть неоткрытые окна (завершение боя не оставляет паузы).

    Возвращает число отменённых окон. Без flush: вызывающий завершает
    операцию сам.
    """
    windows = (
        await session.execute(
            select(CombatReactionWindow)
            .where(
                CombatReactionWindow.session_id == session_id,
                CombatReactionWindow.status == "pending",
            )
            .options(lazyload("*"))
        )
    ).scalars().all()

    if not windows:
        return 0

    now = datetime.now(timezone.utc)

    for window in windows:
        window.status = "cancelled"
        window.decided_by = actor_id
        window.decided_at = now

    return len(windows)