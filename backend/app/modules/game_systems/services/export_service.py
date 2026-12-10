# backend/app/modules/game_systems/services/export_service.py

"""Экспорт игровой системы в структурированный пакет (ТЗ §8).

ТЗ: «Собственные … системы … экспортируются в структурированный пакет
с версией формата … в пределах прав». Пакет не раскрывает закрытое:
он собирается только для того, кому разрешена операция EXPORT.

Состав пакета:
- карточка системы;
- последние опубликованные версии текста и механики;
- текущий комплект системы;
- собранный документ (профиль правил) текущего комплекта.
"""

from __future__ import annotations
from datetime import datetime, timezone
from typing import Any
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from backend.app.modules.game_systems import errors
from backend.app.modules.game_systems.models.game_systems import GameSystem
from backend.app.modules.game_systems.models.system_versions import (
	GameSystemMechanicVersion,
	GameSystemTextVersion,
	GameSystemVersion,
)
from backend.app.modules.game_systems.services import access_service
from backend.app.modules.game_systems.services.version_service import _load_document

SYSTEMS = GameSystem.__table__
TEXT_VERSIONS = GameSystemTextVersion.__table__
MECHANIC_VERSIONS = GameSystemMechanicVersion.__table__
SYSTEM_VERSIONS = GameSystemVersion.__table__

#: Идентификатор формата пакета: по нему импорт отличает свой файл.
EXPORT_FORMAT = "worldloom.game_system"
#: Версия формата пакета. Меняется только при несовместимом изменении состава.
EXPORT_FORMAT_VERSION = 1


def _iso(value: datetime | None) -> str | None:
	return value.isoformat() if value is not None else None


async def _latest_version(
	session: AsyncSession, system_id: UUID, table,
) -> dict[str, Any] | None:
	"""Последняя опубликованная версия текста или механики."""
	row = (
		await session.execute(
			select(
				table.c.id,
				table.c.version_number,
				table.c.source_draft_revision,
				table.c.published_at,
			)
			.where(table.c.system_id == system_id)
			.order_by(table.c.version_number.desc())
			.limit(1)
		)
	).mappings().one_or_none()

	if row is None:
		return None

	return {
		"id": str(row["id"]),
		"version_number": row["version_number"],
		"source_draft_revision": row["source_draft_revision"],
		"published_at": _iso(row["published_at"]),
	}


async def _current_bundle(session: AsyncSession, version_id: UUID | None) -> dict[str, Any] | None:
	"""Текущий комплект системы, если он привязан."""
	if version_id is None:
		return None

	row = (
		await session.execute(
			select(SYSTEM_VERSIONS).where(SYSTEM_VERSIONS.c.id == version_id)
		)
	).mappings().one_or_none()

	return dict(row) if row is not None else None


def _bundle_json(bundle: dict[str, Any]) -> dict[str, Any]:
	"""Представление комплекта для JSON-пакета."""
	return {
		"id": str(bundle["id"]),
		"version_number": bundle["version_number"],
		"text_version_id": str(bundle["text_version_id"]) if bundle["text_version_id"] else None,
		"mechanic_version_id": str(bundle["mechanic_version_id"]),
		"published_at": _iso(bundle["published_at"]),
	}


async def export_system(session: AsyncSession, system_id: UUID, user) -> dict[str, Any]:
	"""Собрать пакет экспорта системы.

	Требует право EXPORT: публичная карточка его не даёт, архивная система
	остаётся экспортируемой владельцем и администратором контента.
	"""
	await access_service.require_system_access(
		session,
		system_id,
		user,
		access_service.SystemPermission.EXPORT,
		active_only=False,
	)

	system_row = (
		await session.execute(
			select(
				SYSTEMS.c.id,
				SYSTEMS.c.name,
				SYSTEMS.c.slug,
				SYSTEMS.c.description,
				SYSTEMS.c.visibility_scope,
				SYSTEMS.c.owner_id,
				SYSTEMS.c.is_active,
				SYSTEMS.c.rules_engine_version,
				SYSTEMS.c.origin_system_id,
				SYSTEMS.c.origin_kind,
				SYSTEMS.c.current_version_id,
			).where(SYSTEMS.c.id == system_id)
		)
	).mappings().one_or_none()

	if system_row is None:
		raise errors.GameSystemNotFound("Игровая система не найдена")

	system = dict(system_row)
	bundle = await _current_bundle(session, system["current_version_id"])

	document: dict[str, Any] | None = None

	if bundle is not None:
		try:
			loaded = await _load_document(
				session,
				{"id": str(system["id"])},
				bundle,
			)
		except errors.GameSystemRulesStorageError:
			# Пакет не обещает восстановления внутри WorldLoom: повреждённый
			# комплект отмечается, а не роняет экспорт карточки.
			document = None
		else:
			document = {
				"version_id": str(bundle["id"]),
				"rules": loaded.rules.model_dump(mode="json"),
				"rules_engine_version": loaded.rules_engine_version,
			}

	return {
		"format": EXPORT_FORMAT,
		"format_version": EXPORT_FORMAT_VERSION,
		"exported_at": datetime.now(timezone.utc).isoformat(),
		"system": {
			"id": str(system["id"]),
			"name": system["name"],
			"slug": system["slug"],
			"description": system["description"],
			"visibility_scope": system["visibility_scope"],
			"owner_id": str(system["owner_id"]) if system["owner_id"] else None,
			"is_active": system["is_active"],
			"rules_engine_version": system["rules_engine_version"],
			"origin": (
				{
					"system_id": str(system["origin_system_id"]),
					"kind": system["origin_kind"],
				}
				if system["origin_system_id"]
				else None
			),
		},
		"latest_publications": {
			"text": await _latest_version(session, system_id, TEXT_VERSIONS),
			"mechanic": await _latest_version(session, system_id, MECHANIC_VERSIONS),
		},
		"current_version": _bundle_json(bundle) if bundle is not None else None,
		"document": document,
	}
