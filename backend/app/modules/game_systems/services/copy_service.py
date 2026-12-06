# backend/app/modules/game_systems/services/copy_service.py

"""Независимая копия и связанная производная игровой системы (§14.1).

ТЗ различает два результата работы с чужой системой:

* ``copy`` — независимая копия: собственная карточка, собственный черновик,
  новый владелец; дальнейшая судьба оригинала на неё не влияет;
* ``derive`` — производная: тот же перенос содержания, но связь с источником
  сохраняется открыто.

Обе операции требуют отдельного права (``SystemPermission.COPY`` или
``SystemPermission.DERIVE``) и закрыты, если оригинал снят с публикации или
архивирован: закрытие оригинала запрещает новые подключения (§14.1).

Созданная карточка всегда приватна и принадлежит актору: копирование не
расширяет видимость и не выдаёт прав на оригинал. Переносятся только
рабочие черновики системы. Опубликованные снимки не копируются — они
неизменяемы и закреплены за оригиналом, а ссылка на основу движка
сбрасывается, чтобы копия не читала версии оригинала и его закрытые основы.
"""

from __future__ import annotations
from typing import Any, Mapping
from uuid import UUID, uuid4
from sqlalchemy import insert, null, select
from sqlalchemy.ext.asyncio import AsyncSession
from backend.app.modules.game_systems import errors
from backend.app.modules.game_systems.models.game_systems import GameSystem
from backend.app.modules.game_systems.models.system_versions import (
	GameSystemMechanicDraft,
	GameSystemTextDraft,
)
from backend.app.modules.game_systems.schemas.game_system_copy import GameSystemCopyRead
from backend.app.modules.game_systems.services import access_service
from backend.app.modules.users.models.user import User


_SYSTEMS = GameSystem.__table__
_MECHANIC_DRAFTS = GameSystemMechanicDraft.__table__
_TEXT_DRAFTS = GameSystemTextDraft.__table__

COPY = "copy"
DERIVE = "derive"

#: Подписи автоматически подобранных названия и кода.
_ORIGIN_LABELS = {
	COPY: "копия",
	DERIVE: "производная",
}

_NAME_LIMIT = 100
_SLUG_LIMIT = 100
_IDENTIFIER_ATTEMPTS = 20


def _clip(value: str, limit: int) -> str:
	"""Укоротить строку до предела, не отрезав середину слова на дефисе."""
	clipped = value[:limit].rstrip()

	return clipped.rstrip("-") or value[:limit]


def _wanted_identifiers(source: Mapping[str, Any], kind: str, name: str | None, slug: str | None) -> tuple[str, str]:
	"""Собрать название и код созданной карточки.

	Пустое поле подбирается из источника с подписью вида «название (копия)»;
	заданное вручную остаётся как есть — его коллизию решает вызывающий слой.
	"""
	label = _ORIGIN_LABELS[kind]

	if name is None:
		name = f"{_clip(source['name'], _NAME_LIMIT - len(label) - 3)} ({label})"

	if slug is None:
		slug = f"{_clip(source['slug'], _SLUG_LIMIT - len(kind) - 1)}-{kind}"

	return name, slug


async def _is_taken(session: AsyncSession, *, name: str | None = None, slug: str | None = None) -> bool:
	"""Занято ли название или код другой карточкой."""
	condition = _SYSTEMS.c.name == name if name is not None else _SYSTEMS.c.slug == slug

	return (
		await session.execute(select(_SYSTEMS.c.id).where(condition).limit(1))
	).scalar_one_or_none() is not None


async def _free_identifiers(session: AsyncSession, base_name: str, base_slug: str, *,
	name_explicit: bool, slug_explicit: bool) -> tuple[str, str]:
	"""Подобрать свободную пару название/код, обходя глобальные уникальности.

	Название и код заданы вручную по отдельности: занятое явное значение
	отказывается, подобранное автоматически получает следующий суффикс.
	"""
	for attempt in range(1, _IDENTIFIER_ATTEMPTS + 1):
		name_suffix = "" if attempt == 1 else f" ({attempt})"
		slug_suffix = "" if attempt == 1 else f"-{attempt}"
		name = _clip(base_name, _NAME_LIMIT - len(name_suffix)) + name_suffix
		slug = _clip(base_slug, _SLUG_LIMIT - len(slug_suffix)) + slug_suffix

		if not await _is_taken(session, name=name):
			if not await _is_taken(session, slug=slug):
				return name, slug

			if slug_explicit:
				raise errors.GameSystemRulesConflict(
					"Игровая система с таким кодом уже существует"
				)
		elif name_explicit:
			raise errors.GameSystemRulesConflict(
				"Игровая система с таким названием уже существует"
			)

	raise errors.GameSystemRulesConflict(
		"Не удалось подобрать свободное название или код для копии"
	)


async def _lock_source(session: AsyncSession, system_id: UUID) -> Mapping[str, Any]:
	"""Заблокировать карточку источника и отказать по архивной записи.

	Снятие с публикации означает «закрыто»: новые копии и производные к
	такой системе не создаются (§14.1), а ранее созданные остаются нетронутыми.
	"""
	system = (
		await session.execute(
			select(_SYSTEMS)
			.where(_SYSTEMS.c.id == system_id)
			.with_for_update()
		)
	).mappings().one_or_none()

	if system is None or not system["is_active"]:
		raise errors.GameSystemNotFound("Игровая система не найдена")

	return system


async def _draft_rows(session: AsyncSession, system_id: UUID) -> tuple[Mapping[str, Any] | None, Mapping[str, Any] | None]:
	"""Прочитать рабочие черновики источника согласованным снимком."""
	mechanic = (
		await session.execute(
			select(_MECHANIC_DRAFTS)
			.where(_MECHANIC_DRAFTS.c.system_id == system_id)
			.with_for_update(read=True)
		)
	).mappings().one_or_none()

	text = (
		await session.execute(
			select(_TEXT_DRAFTS)
			.where(_TEXT_DRAFTS.c.system_id == system_id)
			.with_for_update(read=True)
		)
	).mappings().one_or_none()

	return mechanic, text


async def _carry_drafts(session: AsyncSession, system_id: UUID, mechanic, text) -> int | None:
	"""Перенести черновики в новую карточку как самостоятельные ревизии 1.

	Основа движка и переопределения не переносятся: копия обязана считать
	свой сохранённый профиль, а не читать версии оригинала или его основы.
	"""
	if mechanic is not None:
		await session.execute(
			insert(_MECHANIC_DRAFTS)
			.values(
				id=uuid4(),
				system_id=system_id,
				engine_version_id=None,
				# JSONB со значением None сериализуется в jsonb 'null', а не в
				# SQL NULL, и нарушает ck_..._engine_origin. Нужен явный NULL.
				mechanic_overrides_json=null(),
				mechanic_json=mechanic["mechanic_json"],
				revision=1,
			)
		)

	if text is not None:
		await session.execute(
			insert(_TEXT_DRAFTS)
			.values(
				id=uuid4(),
				system_id=system_id,
				text_json=text["text_json"],
				revision=1,
			)
		)

	return None if mechanic is None else 1


async def _reproduce(session: AsyncSession, system_id: UUID, user: User | None, kind: str, *,
	name: str | None = None, slug: str | None = None) -> GameSystemCopyRead:
	"""Создать копию или производную: одна последовательность для обоих видов."""
	if session.new or session.dirty or session.deleted:
		raise RuntimeError("Операция требует сессии без ожидающих ORM-изменений")

	if user is None:
		raise errors.GameSystemAccessDenied("Недостаточно прав для операции с игровой системой")

	permission = access_service.SystemPermission.COPY if kind == COPY else access_service.SystemPermission.DERIVE
	await access_service.require_system_access(session, system_id, user, permission)

	source = await _lock_source(session, system_id)
	base_name, base_slug = _wanted_identifiers(source, kind, name, slug)
	final_name, final_slug = await _free_identifiers(
		session,
		base_name,
		base_slug,
		name_explicit=name is not None,
		slug_explicit=slug is not None,
	)

	created = (
		await session.execute(
			insert(_SYSTEMS)
			.values(
				id=uuid4(),
				name=final_name,
				slug=final_slug,
				rules_engine_version=source["rules_engine_version"],
				description=source["description"],
				owner_id=user.id,
				# Копия чужой системы не попадает в общий каталог сама по себе.
				visibility_scope=access_service.PRIVATE_SCOPE,
				is_active=True,
				origin_system_id=source["id"],
				origin_kind=kind,
			)
			.returning(*_SYSTEMS.c)
		)
	).mappings().one()

	mechanic, text = await _draft_rows(session, system_id)
	draft_revision = await _carry_drafts(session, created["id"], mechanic, text)

	return GameSystemCopyRead(
		system_id=created["id"],
		origin_system_id=created["origin_system_id"],
		origin_kind=created["origin_kind"],
		name=created["name"],
		slug=created["slug"],
		visibility_scope=created["visibility_scope"],
		draft_revision=draft_revision,
	)


async def copy_system(session: AsyncSession, system_id: UUID, user: User | None, *,
	name: str | None = None, slug: str | None = None) -> GameSystemCopyRead:
	"""Независимая копия системы (§14.1): право ``copy``."""
	return await _reproduce(session, system_id, user, COPY, name=name, slug=slug)


async def derive_system(session: AsyncSession, system_id: UUID, user: User | None, *,
	name: str | None = None, slug: str | None = None) -> GameSystemCopyRead:
	"""Связанная производная системы (§14.1): право ``derive``."""
	return await _reproduce(session, system_id, user, DERIVE, name=name, slug=slug)
