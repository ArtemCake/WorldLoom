# backend/app/modules/users/services/achievements.py

"""Достижения и репутация: каталог в коде, прогресс и получение в БД.

Каталог достижений задаётся в коде (спецификации с счётчиками по фактическим
данным). В БД хранится только прогресс пользователя и момент получения.
Репутация — производная величина: сумма наград всех полученных достижений,
поэтому пересчёт идемпотентен и не требует учёта «уже начисленного».
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import datetime, timezone
from uuid import UUID

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from backend.app.modules.users.models.achievement import UserAchievement
from backend.app.modules.users.models.friendship import Friendship
from backend.app.modules.users.models.user import User


@dataclass(frozen=True)
class AchievementSpec:
	"""Описание одного достижения и способ посчитать прогресс."""

	code: str
	title: str
	description: str
	target: int
	reputation_reward: int
	count: Callable[[AsyncSession, UUID], Awaitable[int]]


async def _count_games(session: AsyncSession, user_id: UUID) -> int:
	from backend.app.modules.games.models.lobby import Game

	return await session.scalar(select(func.count(Game.id)).where(Game.master_id == user_id)) or 0


async def _count_characters(session: AsyncSession, user_id: UUID) -> int:
	from backend.app.modules.characters.models import Character

	return await session.scalar(select(func.count(Character.id)).where(Character.user_id == user_id)) or 0


async def _count_spells(session: AsyncSession, user_id: UUID) -> int:
	from backend.app.modules.catalog.models.magic import Spell

	return await session.scalar(select(func.count(Spell.id)).where(Spell.owner_id == user_id)) or 0


async def _count_worlds(session: AsyncSession, user_id: UUID) -> int:
	from backend.app.modules.worlds.models.world import World

	return await session.scalar(select(func.count(World.id)).where(World.owner_id == user_id)) or 0


async def _count_friends(session: AsyncSession, user_id: UUID) -> int:
	return await session.scalar(
		select(func.count(func.distinct(Friendship.friend_user_id)))
		.where(Friendship.user_id == user_id, Friendship.status == "accepted")
	) or 0


# Каталог достижений. Порядок определяет порядок вывода.
ACHIEVEMENTS: tuple[AchievementSpec, ...] = (
	AchievementSpec(
		code="first_game",
		title="Первая игра",
		description="Создайте свою первую игру.",
		target=1,
		reputation_reward=10,
		count=_count_games,
	),
	AchievementSpec(
		code="first_character",
		title="Первый персонаж",
		description="Создайте своего первого персонажа.",
		target=1,
		reputation_reward=10,
		count=_count_characters,
	),
	AchievementSpec(
		code="first_spell",
		title="Первое заклинание",
		description="Создайте своё первое заклинание.",
		target=1,
		reputation_reward=10,
		count=_count_spells,
	),
	AchievementSpec(
		code="first_world",
		title="Первый мир",
		description="Создайте свой первый мир.",
		target=1,
		reputation_reward=10,
		count=_count_worlds,
	),
	AchievementSpec(
		code="five_friends",
		title="Компания",
		description="Добавьте пять друзей.",
		target=5,
		reputation_reward=25,
		count=_count_friends,
	),
	AchievementSpec(
		code="ten_characters",
		title="Коллекционер",
		description="Создайте десять персонажей.",
		target=10,
		reputation_reward=50,
		count=_count_characters,
	),
)

_ACHIEVEMENTS_BY_CODE: dict[str, AchievementSpec] = {spec.code: spec for spec in ACHIEVEMENTS}


@dataclass(frozen=True)
class AchievementView:
	"""Достижение с текущим прогрессом пользователя для отображения."""

	code: str
	title: str
	description: str
	target: int
	reputation_reward: int
	progress: int
	is_completed: bool
	completed_at: datetime | None


@dataclass(frozen=True)
class EvaluationResult:
	"""Итог пересчёта достижений пользователя."""

	newly_completed: list[str]
	reputation: int


def _achievement_or_raise(code: str) -> AchievementSpec:
	spec = _ACHIEVEMENTS_BY_CODE.get(code)
	if spec is None:
		raise ValueError(f"Неизвестный код достижения: {code}")
	return spec


async def _load_progress_map(session: AsyncSession, user_id: UUID) -> dict[str, UserAchievement]:
	rows = await session.scalars(select(UserAchievement).where(UserAchievement.user_id == user_id))
	return {row.achievement_code: row for row in rows}


async def _apply_progress(session: AsyncSession, user_id: UUID, progress_by_code: dict[str, int]) -> EvaluationResult:
	"""Применить прогресс достижений к строкам пользователя и зафиксировать новые.

	Достижение считается полученным, когда прогресс достиг цели; момент
	получения фиксируется один раз. Репутация пересчитывается как сумма наград
	всех полученных достижений, поэтому повторный вызов идемпотентен.
	"""
	progress_map = await _load_progress_map(session, user_id)
	newly_completed: list[str] = []
	reputation = 0

	for spec in ACHIEVEMENTS:
		progress = progress_by_code.get(spec.code, 0)
		row = progress_map.get(spec.code)

		if row is None:
			row = UserAchievement(user_id=user_id, achievement_code=spec.code, progress=progress)
			session.add(row)
			progress_map[spec.code] = row

		row.progress = progress

		if progress >= spec.target:
			if not row.is_completed:
				row.is_completed = True
				row.completed_at = datetime.now(timezone.utc)
				newly_completed.append(spec.code)
			reputation += spec.reputation_reward
		else:
			# Достижение не получено: сбросить флаг на случай отката счётчика.
			row.is_completed = False
			row.completed_at = None

	user = await session.get(User, user_id)
	if user is not None:
		user.reputation = reputation

	await session.commit()

	return EvaluationResult(newly_completed=newly_completed, reputation=reputation)


async def evaluate_user(session: AsyncSession, user_id: UUID) -> EvaluationResult:
	"""Пересчитать прогресс всех достижений по фактическим счётчикам и применить его."""
	progress_by_code: dict[str, int] = {}

	for spec in ACHIEVEMENTS:
		progress_by_code[spec.code] = await spec.count(session, user_id)

	return await _apply_progress(session, user_id, progress_by_code)


async def get_user_achievements(session: AsyncSession, user_id: UUID) -> list[AchievementView]:
	"""Список достижений пользователя: каталог плюс текущий прогресс.

	Перед выдачей прогресс пересчитывается, чтобы данные были актуальными.
	"""
	await evaluate_user(session, user_id)

	progress_map = await _load_progress_map(session, user_id)
	result: list[AchievementView] = []

	for spec in ACHIEVEMENTS:
		row = progress_map.get(spec.code)
		result.append(AchievementView(
			code=spec.code,
			title=spec.title,
			description=spec.description,
			target=spec.target,
			reputation_reward=spec.reputation_reward,
			progress=row.progress if row else 0,
			is_completed=row.is_completed if row else False,
			completed_at=row.completed_at if row else None,
		))

	return result