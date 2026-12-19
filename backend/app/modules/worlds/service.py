# backend/app/modules/worlds/service.py

"""Чтение, изменение и совместимость игровых миров.

Видимость карточки mirrors access_service для систем: публичный мир виден
всем, остальное — владельцу и праву раздела «контент». Закрытый мир отвечает
«не найден», чтобы отказ не раскрывал его существование (ТЗ §2).

Область ``limited`` зарезервирована под доступ выбранным пользователям:
делегированные роли мира относятся к открытому решению ОП-19 и не
согласованы, поэтому до их появления ``limited`` читается как ``private`` —
сервер не выдаёт закрытый мир посторонним.
"""

from __future__ import annotations
from uuid import UUID
from sqlalchemy import func, or_, select, true
from sqlalchemy.ext.asyncio import AsyncSession
from backend.app.modules.game_systems.models.game_systems import GameSystem
from backend.app.modules.users.models.user import User
from backend.app.modules.worlds import errors
from backend.app.modules.worlds.models.world import World


PUBLIC_SCOPE = "public"
LIMITED_SCOPE = "limited"
PRIVATE_SCOPE = "private"

VISIBILITY_SCOPES: frozenset[str] = frozenset({PRIVATE_SCOPE, LIMITED_SCOPE, PUBLIC_SCOPE})

_WORLD = World.__table__


def visible_condition(viewer_id: UUID | None, *, can_manage: bool = False):
	"""SQL-условие видимости мира для каталога и поиска."""
	if can_manage:
		return true()

	if viewer_id is None:
		return _WORLD.c.visibility_scope == PUBLIC_SCOPE

	return or_(
		_WORLD.c.visibility_scope == PUBLIC_SCOPE,
		_WORLD.c.owner_id == viewer_id,
	)


async def list_worlds(session: AsyncSession, *, viewer_id: UUID | None = None, can_manage: bool = False,
        system_id: UUID | None = None, search: str | None = None, only_unassigned: bool = False,
        limit: int = 50, offset: int = 0) -> list[World]:
	"""Каталог миров с фильтром по системе и поиском по названию.

	``only_unassigned`` отдаёт миры без привязки к системе — отдельный случай
	фильтра, а не «все миры»: просмотр фильтра ничего не применяет (ТЗ §5).
	"""
	statement = (
		select(World)
		.where(
			World.is_active.is_(True),
			visible_condition(viewer_id, can_manage=can_manage),
		)
		.order_by(World.name, World.id)
		.limit(max(1, min(limit, 200)))
		.offset(max(0, offset))
	)

	if only_unassigned:
		statement = statement.where(World.system_id.is_(None))
	elif system_id is not None:
		statement = statement.where(World.system_id == system_id)

	if search:
		pattern = f"%{search.strip()}%"
		statement = statement.where(or_(World.name.ilike(pattern), World.slug.ilike(pattern)))

	result = await session.execute(statement)
	return list(result.scalars().all())


async def get_world(session: AsyncSession, world_id: UUID, *, viewer_id: UUID | None = None, can_manage: bool = False,
        active_only: bool = True) -> World:
	"""Прочитать мир; недоступный мир неотличим от отсутствующего."""
	statement = select(World).where(World.id == world_id)

	if active_only:
		statement = statement.where(World.is_active.is_(True))

	world = (
		await session.execute(statement.limit(1))
	).scalar_one_or_none()

	if world is None:
		raise errors.WorldNotFound("Мир не найден")

	if not can_manage and world.visibility_scope != PUBLIC_SCOPE and world.owner_id != viewer_id:
		raise errors.WorldNotFound("Мир не найден")

	return world


async def _check_card_unique(session: AsyncSession, name: str, slug: str, exclude_id: UUID | None = None) -> None:
	statement = select(_WORLD.c.id).where(or_(_WORLD.c.name == name, _WORLD.c.slug == slug))

	if exclude_id is not None:
		statement = statement.where(_WORLD.c.id != exclude_id)

	if (await session.execute(statement.limit(1))).scalar_one_or_none() is not None:
		raise errors.WorldConflict("Мир с таким названием или кодом уже существует")


async def _require_system(session: AsyncSession, system_id: UUID) -> GameSystem:
	"""Мир привязывается только к существующей активной системе."""
	system = (
		await session.execute(
			select(GameSystem)
			.where(GameSystem.id == system_id, GameSystem.is_active.is_(True))
			.limit(1)
		)
	).scalar_one_or_none()

	if system is None:
		raise errors.WorldConflict("Игровая система не найдена или недоступна")

	return system


async def create_world(session: AsyncSession, *, name: str, slug: str, description: str | None, system_id: UUID | None,
        visibility_scope: str, owner_id: UUID | None) -> World:
	"""Создать карточку мира."""
	await _check_card_unique(session, name, slug)

	if system_id is not None:
		await _require_system(session, system_id)

	world = World(
		name=name,
		slug=slug,
		description=description,
		system_id=system_id,
		owner_id=owner_id,
		visibility_scope=visibility_scope,
		is_active=True,
	)
	session.add(world)
	await session.flush()
	await session.refresh(world)
	return world


async def update_world(session: AsyncSession, world_id: UUID, *, viewer_id: UUID | None = None, can_manage: bool = False,
        name: str | None = None, slug: str | None = None, description: str | None = None, system_id: UUID | None = None,
        visibility_scope: str | None = None, clear_system: bool = False) -> World:
	"""Изменить карточку мира.

	Смена привязанной системы проверяется на существующие игры: мир уже
	используется, и молча перенести его на другую систему нельзя — игры
	останутся с несовместимым миром (ТЗ §5).
	"""
	world = await get_world(session, world_id, viewer_id=viewer_id, can_manage=can_manage, active_only=False)
	_require_owner(world, viewer_id, can_manage)

	if name is not None and name != world.name:
		await _check_card_unique(session, name, slug or world.slug, exclude_id=world.id)
		world.name = name

	if slug is not None and slug != world.slug:
		await _check_card_unique(session, world.name, slug, exclude_id=world.id)
		world.slug = slug

	if description is not None:
		world.description = description

	if visibility_scope is not None:
		world.visibility_scope = visibility_scope

	if clear_system and world.system_id is not None:
		await _reject_if_used(session, world.id)
		world.system_id = None
	elif system_id is not None and system_id != world.system_id:
		if world.system_id is not None:
			await _reject_if_used(session, world.id)

		await _require_system(session, system_id)
		world.system_id = system_id

	await session.flush()
	await session.refresh(world)
	return world


def _require_owner(world: World, viewer_id: UUID | None, can_manage: bool) -> None:
	"""Изменить мир может владелец или право раздела «контент»."""
	if can_manage:
		return

	if world.owner_id is None or world.owner_id != viewer_id:
		raise errors.WorldNotFound("Мир не найден")


async def _reject_if_used(session: AsyncSession, world_id: UUID) -> None:
	"""Не менять привязку мира, на который опираются игры."""
	from backend.app.modules.games.models.lobby import Game

	count = (
		await session.execute(
			select(func.count())
			.select_from(Game)
			.where(Game.world_id == world_id)
		)
	).scalar_one()

	if count:
		raise errors.WorldConflict(
			f"Мир используют {count} игр: смена системы или снятие привязки сделает их несовместимыми"
		)


def compatibility(world: World, system_id: UUID | None) -> str:
	"""Совместим ли мир с системой игры.

	``unassigned`` — мир без привязки, подходит любой системе;
	``compatible`` — система совпадает;
	``incompatible`` — мир описан для другой системы.
	"""
	if world.system_id is None:
		return "unassigned"

	if system_id is None or world.system_id == system_id:
		return "compatible"

	return "incompatible"


def assert_compatible(world: World, system_id: UUID) -> None:
	"""Запретить закреплять за игрой мир другой системы.

	Диагностика без готового решения: интерфейс сам предлагает «изменить или
	снять фильтр» (ТЗ §5), поэтому сервер только констатирует несовместимость.
	"""
	if compatibility(world, system_id) == "incompatible":
		raise errors.WorldIncompatible("Мир относится к другой игровой системе")


async def deactivate_world(session: AsyncSession, world_id: UUID, *, viewer_id: UUID | None = None, can_manage: bool = False) -> World:
	"""Снять мир с публикации: новые подключения запрещены, прежние игры сохраняются.

	ТЗ §14.1: обычное архивирование не трогает уже выданные права. Игры остаются
	со своим миром, но выбрать его в новой игре больше нельзя.
	"""
	world = await get_world(session, world_id, viewer_id=viewer_id, can_manage=can_manage, active_only=False)
	_require_owner(world, viewer_id, can_manage)
	world.is_active = False
	await session.flush()
	return world


async def assert_selectable(session: AsyncSession, world_id: UUID) -> World:
	"""Мир, подключаемый к новой игре: активный и существующий."""
	world = (
		await session.execute(
			select(World)
			.where(World.id == world_id, World.is_active.is_(True))
			.limit(1)
		)
	).scalar_one_or_none()

	if world is None:
		raise errors.WorldNotFound("Мир не найден или недоступен для новых игр")

	return world
