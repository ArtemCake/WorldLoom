# backend/app/modules/game_systems/services/access_service.py

"""Объектные права на игровую систему.

ТЗ §2: просмотр, использование, редактирование, независимое копирование,
связанная производная, экспорт, публикация и делегирование проверяются
отдельно. Владелец разработки управляет правами, публикует и восстанавливает
снимки; редактор меняет черновик и создаёт снимки, но не публикует и не
восстанавливает их.

Источник истины — карточка системы: ``owner_id`` (владелец разработки) плюс
делегированные роли из ``game_system_access_grants`` (``editor`` / ``viewer``).
Область видимости ``visibility_scope`` отвечает за показ карточки:
``private`` — только владельцу и назначенным пользователям, ``limited`` — тем же,
``public`` — всем, но публичность даёт лишь просмотр и использование.

Административное право раздела «контент» даёт полный доступ к содержимому,
не подменяя владельца: передача прав остаётся операцией владельца.
"""

from __future__ import annotations
from dataclasses import dataclass
from enum import StrEnum, unique
from uuid import UUID
from sqlalchemy import or_, select, true
from sqlalchemy.ext.asyncio import AsyncSession
from backend.app.modules.game_systems import errors
from backend.app.modules.game_systems.models.access import GameSystemAccessGrant
from backend.app.modules.game_systems.models.game_systems import GameSystem
from backend.app.modules.users.enums import AdminPermission
from backend.app.modules.users.models.user import User
from backend.app.modules.users.permissions import has_admin_permission


@unique
class SystemPermission(StrEnum):
	"""Отдельно проверяемые операции над игровой системой."""

	VIEW = "view"
	USE = "use"
	EDIT = "edit"
	SNAPSHOT_CREATE = "snapshot_create"
	SNAPSHOT_RESTORE = "snapshot_restore"
	PUBLISH = "publish"
	COPY = "copy"
	DERIVE = "derive"
	EXPORT = "export"
	DELEGATE = "delegate"
	DELETE = "delete"


ROLE_OWNER = "owner"
ROLE_EDITOR = "editor"
ROLE_VIEWER = "viewer"

#: Роли, которые выдаются делегированием. Владелец задаётся полем owner_id.
DELEGABLE_ROLES: frozenset[str] = frozenset({ROLE_EDITOR, ROLE_VIEWER})

PUBLIC_SCOPE = "public"
LIMITED_SCOPE = "limited"
PRIVATE_SCOPE = "private"

#: Области видимости карточки: личный доступ, выбранные пользователи, публичность.
VISIBILITY_SCOPES: frozenset[str] = frozenset({PRIVATE_SCOPE, LIMITED_SCOPE, PUBLIC_SCOPE})

#: Матрица «роль → разрешённые операции». Основание — ТЗ §2 и §14.1.
ROLE_PERMISSIONS: dict[str, frozenset[SystemPermission]] = {
	ROLE_OWNER: frozenset(SystemPermission),
	ROLE_EDITOR: frozenset({
		SystemPermission.VIEW,
		SystemPermission.USE,
		SystemPermission.EDIT,
		SystemPermission.SNAPSHOT_CREATE,
		SystemPermission.COPY,
		SystemPermission.DERIVE,
		SystemPermission.EXPORT,
	}),
	ROLE_VIEWER: frozenset({
		SystemPermission.VIEW,
		SystemPermission.USE,
	}),
}

#: Операции, которые даёт сама публичная область видимости без роли в системе.
#: Публичная карточка не открывает черновик, снимки, публикацию и экспорт.
PUBLIC_SCOPE_PERMISSIONS: frozenset[SystemPermission] = frozenset({
	SystemPermission.VIEW,
	SystemPermission.USE,
})


def can_manage_content(user: User | None) -> bool:
	"""Проверить административное право раздела «контент»."""
	if user is None:
		return False

	return has_admin_permission(
		user.roles,
		user.admin_permissions,
		AdminPermission.CONTENT,
	)


def role_grants(role: str | None) -> frozenset[SystemPermission]:
	"""Вернуть операции роли; неизвестная роль не даёт ничего."""
	if role is None:
		return frozenset()

	return ROLE_PERMISSIONS.get(role, frozenset())


def effective_permissions(scope: str, role: str | None, *, manages_content: bool = False) -> frozenset[SystemPermission]:
	"""Собрать операции системы для роли с учётом области видимости."""
	if manages_content:
		return frozenset(SystemPermission)

	permissions = role_grants(role)

	if scope == PUBLIC_SCOPE:
		permissions = permissions | PUBLIC_SCOPE_PERMISSIONS

	return permissions


def can(scope: str, role: str | None, permission: SystemPermission, *, manages_content: bool = False) -> bool:
	"""Проверить операцию по области видимости и роли без обращения к базе."""
	return permission in effective_permissions(scope, role, manages_content=manages_content)


def is_visible(scope: str, role: str | None, *, manages_content: bool = False) -> bool:
	"""Показана ли карточка актору.

	Публикация не равна публичности: закрытая система остаётся невидимой для
	посторонних, даже если у них есть административное право раздела.
	"""
	if manages_content or role is not None:
		return True

	return scope == PUBLIC_SCOPE


@dataclass(frozen=True)
class SystemAccess:
	"""Результат проверки: система и роль актора в ней."""

	system: GameSystem
	role: str | None
	manages_content: bool

	@property
	def is_owner(self) -> bool:
		return self.role == ROLE_OWNER

	def allows(self, permission: SystemPermission) -> bool:
		"""Проверить операцию для этого доступа."""
		return can(
			self.system.visibility_scope,
			self.role,
			permission,
			manages_content=self.manages_content,
		)

	@property
	def visible(self) -> bool:
		return is_visible(
			self.system.visibility_scope,
			self.role,
			manages_content=self.manages_content,
		)


def visible_condition(viewer_id: UUID | None, *, manages_content: bool = False):
	"""SQL-условие видимости карточки системы для каталога и поиска.

	Фильтрация выполняется запросом, а не правкой ORM-объектов: выданный набор
	объектов остаётся пригодным для записи. Публичные системы видят все,
	остальные — только владелец, назначенные пользователи и право раздела.
	"""
	if manages_content:
		return true()

	conditions = [GameSystem.visibility_scope == PUBLIC_SCOPE]

	if viewer_id is not None:
		conditions.append(GameSystem.owner_id == viewer_id)
		conditions.append(
			select(GameSystemAccessGrant.id)
			.where(
				GameSystemAccessGrant.system_id == GameSystem.id,
				GameSystemAccessGrant.user_id == viewer_id,
				GameSystemAccessGrant.is_active.is_(True),
			)
			.exists()
		)

	return or_(*conditions)


def _role_of(system: GameSystem, user: User | None, grant_role: str | None) -> str | None:
	"""Свести владельца, делегированную роль и анонимность к одной роли."""
	if user is None:
		return None

	if system.owner_id is not None and system.owner_id == user.id:
		return ROLE_OWNER

	return grant_role


async def load_grant_role(session: AsyncSession, system_id: UUID, user_id: UUID) -> str | None:
	"""Прочитать активную делегированную роль пользователя в системе."""
	return (
		await session.execute(
			select(GameSystemAccessGrant.role)
			.where(
				GameSystemAccessGrant.system_id == system_id,
				GameSystemAccessGrant.user_id == user_id,
				GameSystemAccessGrant.is_active.is_(True),
			)
			.limit(1)
		)
	).scalar_one_or_none()


async def get_access(session: AsyncSession, system_id: UUID, user: User | None, *, active_only: bool = True) -> SystemAccess:
	"""Собрать доступ к системе, не проверяя конкретную операцию.

	Отсутствующая или снятая с публикации система даёт ``GameSystemNotFound``.
	"""
	statement = select(GameSystem).where(GameSystem.id == system_id)

	if active_only:
		statement = statement.where(GameSystem.is_active.is_(True))

	system = (
		await session.execute(statement.limit(1))
	).scalar_one_or_none()

	if system is None:
		raise errors.GameSystemNotFound("Игровая система не найдена")

	grant_role = None

	if user is not None:
		grant_role = await load_grant_role(session, system_id, user.id)

	return SystemAccess(
		system=system,
		role=_role_of(system, user, grant_role),
		manages_content=can_manage_content(user),
	)


async def require_system_access(session: AsyncSession, system_id: UUID, user: User | None, permission: SystemPermission, *,
        active_only: bool = True) -> SystemAccess:
	"""Требовать операцию над системой.

	Невидимая система даёт ``GameSystemNotFound`` — отказ не раскрывает закрытые
	данные. Видимая, но запрещённая операция даёт ``GameSystemAccessDenied``.
	``active_only=False`` используют административный просмотр и чтение архива,
	где снятая с публикации система доступна по прямому адресу.
	"""
	access = await get_access(session, system_id, user, active_only=active_only)

	if not access.visible:
		raise errors.GameSystemNotFound("Игровая система не найдена")

	if not access.allows(permission):
		raise errors.GameSystemAccessDenied("Недостаточно прав для операции с игровой системой")

	return access
