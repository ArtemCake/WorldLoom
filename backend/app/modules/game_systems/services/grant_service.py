# backend/app/modules/game_systems/services/grant_service.py

"""Выдача и снятие делегированных ролей игровой системы.

Право ``delegate`` принадлежит владельцу разработки и административному
праву раздела «контент» (ТЗ §2: «Владелец разработки управляет правами»).
Смена владельца здесь не выполняется: это отдельная операция передачи.
"""

from __future__ import annotations
from uuid import UUID
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import lazyload
from backend.app.modules.game_systems import errors
from backend.app.modules.game_systems.models.access import GameSystemAccessGrant
from backend.app.modules.game_systems.schemas.game_system_access import (GameSystemAccessGrantRead, GameSystemAccessRead)
from backend.app.modules.game_systems.services import access_service
from backend.app.modules.users.models.user import User


def _validate_role(role: str) -> str:
	"""Принять только делегируемую роль."""
	if role not in access_service.DELEGABLE_ROLES:
		raise errors.GameSystemAccessGrantError(
			"Можно выдать роль editor или viewer"
		)

	return role


def _read(grant: GameSystemAccessGrant) -> GameSystemAccessGrantRead:
	return GameSystemAccessGrantRead(
		user_id=grant.user_id,
		role=grant.role,
		granted_by=grant.granted_by,
		is_active=grant.is_active,
		created_at=grant.created_at,
	)


async def _require_delegate(session: AsyncSession, system_id: UUID, actor: User | None) -> access_service.SystemAccess:
	"""Проверить право управлять правами системы."""
	return await access_service.require_system_access(
		session,
		system_id,
		actor,
		access_service.SystemPermission.DELEGATE,
		active_only=False,
	)


async def _require_user(session: AsyncSession, user_id: UUID) -> User:
	"""Убедиться, что пользователь существует и активен."""
	user = (
		await session.execute(
			select(User)
			.where(User.id == user_id)
			.options(lazyload("*"))
			.limit(1)
		)
	).scalar_one_or_none()

	if user is None or not user.is_active:
		raise errors.GameSystemAccessGrantError("Пользователь не найден")

	return user


async def _lock_grant(session: AsyncSession, system_id: UUID, user_id: UUID, *, write: bool) -> GameSystemAccessGrant | None:
	statement = (
		select(GameSystemAccessGrant)
		.where(
			GameSystemAccessGrant.system_id == system_id,
			GameSystemAccessGrant.user_id == user_id,
		)
		.limit(1)
	)

	if write:
		statement = statement.with_for_update()

	return (
		await session.execute(statement)
	).scalar_one_or_none()


async def list_access(session: AsyncSession, system_id: UUID, actor: User | None) -> GameSystemAccessRead:
	"""Показать владельца и делегированные роли системы."""
	access = await _require_delegate(session, system_id, actor)
	grants = (
		await session.execute(
			select(GameSystemAccessGrant)
			.where(
				GameSystemAccessGrant.system_id == system_id,
				GameSystemAccessGrant.is_active.is_(True),
			)
			.order_by(GameSystemAccessGrant.created_at)
		)
	).scalars().all()

	return GameSystemAccessRead(
		system_id=system_id,
		owner_id=access.system.owner_id,
		visibility_scope=access.system.visibility_scope,
		actor_role=access.role,
		can_delegate=access.allows(access_service.SystemPermission.DELEGATE),
		grants=[_read(grant) for grant in grants],
	)


async def set_role(session: AsyncSession, system_id: UUID, user_id: UUID, role: str, actor: User | None) -> GameSystemAccessGrantRead:
	"""Выдать или заменить делегированную роль пользователя."""
	_validate_role(role)
	access = await _require_delegate(session, system_id, actor)

	if access.system.owner_id is not None and access.system.owner_id == user_id:
		raise errors.GameSystemAccessGrantError(
			"Владельцу не выдаётся роль: он уже обладает полными правами"
		)

	await _require_user(session, user_id)
	grant = await _lock_grant(session, system_id, user_id, write=True)

	if grant is None:
		grant = GameSystemAccessGrant(
			system_id=system_id,
			user_id=user_id,
			role=role,
			granted_by=None if actor is None else actor.id,
			is_active=True,
		)
		session.add(grant)
		await session.flush()

		return _read(grant)

	grant.role = role
	grant.is_active = True
	grant.granted_by = None if actor is None else actor.id
	await session.flush()

	return _read(grant)


async def revoke_role(session: AsyncSession, system_id: UUID, user_id: UUID, actor: User | None) -> None:
	"""Снять делегированную роль. Повторный отзыв не ошибочен."""
	await _require_delegate(session, system_id, actor)
	grant = await _lock_grant(session, system_id, user_id, write=True)

	if grant is None or not grant.is_active:
		raise errors.GameSystemNotFound("Делегированная роль не найдена")

	grant.is_active = False
	await session.flush()


async def set_visibility(session: AsyncSession, system_id: UUID, visibility_scope: str, actor: User | None) -> GameSystemAccessRead:
	"""Изменить область видимости карточки: личный, выбранные, публичный."""
	if visibility_scope not in access_service.VISIBILITY_SCOPES:
		raise errors.GameSystemAccessGrantError(
			"Допустимы области видимости private, limited и public"
		)

	access = await _require_delegate(session, system_id, actor)
	access.system.visibility_scope = visibility_scope
	await session.flush()

	return await list_access(session, system_id, actor)
