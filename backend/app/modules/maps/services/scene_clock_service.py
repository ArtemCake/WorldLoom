# backend/app/modules/maps/services/scene_clock_service.py

"""Шкала игрового времени сцены (ТЗ §6.4, ПР-17).

Время каждой сцены независимо: операция всегда касается одной строки
``game_scene_clocks`` и не читает и не меняет шкалы других сцен.

Вне боя шкала двигается на длительность действий. Во время боя игровое
время идёт раундами очереди ходов, поэтому продвижение по длительности
действия отклоняется — ручная коррекция мастером остаётся доступной.

Доступ к сцене проверяет ``scene_service.get_scene`` (мастер игры).
Commit, rollback и обработку ошибок выполняет вызывающий слой.
"""

from __future__ import annotations

from uuid import UUID

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import lazyload

from backend.app.modules.characters.models import CharacterSheet
from backend.app.modules.characters.services import effect_service
from backend.app.modules.games.models.lobby import InitiativeTracker
from backend.app.modules.maps import errors
from backend.app.modules.maps.map_scene_models import SCENE_CLOCK_MAX_SECONDS, GameScene, SceneClock, SceneToken
from backend.app.modules.maps.scene_schemas import SceneClockAdvance, SceneClockSet
from backend.app.modules.maps.services import scene_service


async def _scene_combat_state(session: AsyncSession, scene_id: UUID) -> bool:
	"""Идёт ли бой в сессии этой сцены."""
	session_id = (
		await session.execute(
			select(GameScene.session_id).where(GameScene.id == scene_id)
		)
	).scalar_one_or_none()

	if session_id is None:
		return False

	tracker_state = (
		await session.execute(
			select(InitiativeTracker.is_active).where(
				InitiativeTracker.session_id == session_id,
			)
		)
	).scalar_one_or_none()

	return bool(tracker_state)


async def read_scene_clock(session: AsyncSession, scene_id: UUID, actor_id: UUID,
		map_id: UUID | None = None) -> SceneClock | None:
	"""Шкала сцены или None, если её ещё не двигали."""
	await scene_service.get_scene(session, scene_id, actor_id, map_id)

	return (
		await session.execute(
			select(SceneClock).where(SceneClock.scene_id == scene_id)
		)
	).scalar_one_or_none()


async def _lock_clock(session: AsyncSession, scene_id: UUID) -> SceneClock:
	"""Строка шкалы под блокировкой; отсутствующая создаётся с нулём."""
	# Вставка с ON CONFLICT: параллельный запрос не получит конфликт
	# первичного ключа, а последующая блокировка упорядочит изменения.
	await session.execute(
		insert(SceneClock)
		.values(scene_id=scene_id, elapsed_seconds=0)
		.on_conflict_do_nothing(index_elements=["scene_id"])
	)

	return (
		await session.execute(
			select(SceneClock)
			.where(SceneClock.scene_id == scene_id)
			.with_for_update()
		)
	).scalar_one()


async def _tick_scene_effects(session: AsyncSession, scene_id: UUID, seconds: int) -> None:
	"""Течение игрового времени сцены: сдвинуть длительность эффектов (§6.4).

	Цели — игровые листы токенов этой сцены. Чужие листы и листы других
	сцен не затрагиваются: время каждой сцены независимо. Пропавший лист
	пропускается, лист с несколькими токенами тикает один раз.
	"""
	sheet_ids = set(
		(
			await session.execute(
				select(SceneToken.character_sheet_id)
				.where(
					SceneToken.scene_id == scene_id,
					SceneToken.character_sheet_id.is_not(None),
				)
			)
		).scalars().all()
	)

	if not sheet_ids:
		return

	sheets = (
		await session.execute(
			select(CharacterSheet)
			.where(CharacterSheet.id.in_(sheet_ids))
			.options(lazyload("*"))
		)
	).scalars().all()

	for sheet in sheets:
		await effect_service.tick_game_time(session, sheet, seconds)


async def advance_scene_clock(session: AsyncSession, scene_id: UUID, actor_id: UUID,
		data: SceneClockAdvance, map_id: UUID | None = None) -> SceneClock:
	"""Продвинуть время сцены на длительность действия."""
	await scene_service.get_scene(session, scene_id, actor_id, map_id)

	if await _scene_combat_state(session, scene_id):
		raise errors.MapStateConflict(
			"Во время боя время сцены идёт раундами очереди: длительность действия применяется вне боя"
		)

	clock = await _lock_clock(session, scene_id)
	total = clock.elapsed_seconds + data.seconds

	if total > SCENE_CLOCK_MAX_SECONDS:
		raise errors.MapStateConflict("Достигнут предел хранения игрового времени сцены")

	# Эффекты двигаются до изменения шкалы: тик требует сессии без
	# ожидающих ORM-изменений.
	await _tick_scene_effects(session, scene_id, data.seconds)

	clock.elapsed_seconds = total
	clock.last_reason = data.reason
	await session.flush()
	await session.refresh(clock)
	return clock


async def set_scene_clock(session: AsyncSession, scene_id: UUID, actor_id: UUID,
		data: SceneClockSet, map_id: UUID | None = None) -> SceneClock:
	"""Ручная коррекция шкалы мастером (ТЗ §6.4)."""
	await scene_service.get_scene(session, scene_id, actor_id, map_id)
	clock = await _lock_clock(session, scene_id)
	clock.elapsed_seconds = data.elapsed_seconds
	clock.last_reason = data.reason
	await session.flush()
	await session.refresh(clock)
	return clock
