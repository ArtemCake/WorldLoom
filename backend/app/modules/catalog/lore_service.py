# backend/app/modules/catalog/lore_service.py

"""Сервис статей лора.

Видимость: мастер/владелец системы видит все записи своей системы; обычный
пользователь видит публичные (visibility_scope = "public") и собственные
(owner_id = user_id). Удаление мягкое — `is_active = False`, чтобы связи NPC
не терялись (ТЗ §5: мир как объект, лор переживает правки).
"""

from __future__ import annotations

from uuid import UUID

from sqlalchemy import or_, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import lazyload

from backend.app.modules.catalog.errors import CatalogConflict, CatalogNotFound
from backend.app.modules.catalog.lore_schemas import LoreEntryCreate, LoreEntryUpdate
from backend.app.modules.catalog.models.worldbuilding import LoreEntry

# Глубина обхода предков при проверке цикла: больше в книгах лора не бывает,
# а защита от бесконечного цикла обязательна.
_MAX_DEPTH = 20


async def list_lore_entries(
	session: AsyncSession,
	system_id: UUID,
	viewer_id: UUID,
	*,
	entry_type: str | None = None,
	parent_entry_id: UUID | None = None,
	limit: int = 50,
	offset: int = 0,
) -> list[LoreEntry]:
	"""Список статей системы: публичные и собственные."""
	query = (
		select(LoreEntry)
		.options(lazyload("*"))
		.where(
			LoreEntry.system_id == system_id,
			LoreEntry.is_active.is_(True),
			or_(LoreEntry.visibility_scope == "public", LoreEntry.owner_id == viewer_id),
		)
		.order_by(LoreEntry.title)
		.offset(offset)
		.limit(limit)
	)

	if entry_type is not None:
		query = query.where(LoreEntry.entry_type == entry_type)

	if parent_entry_id is not None:
		query = query.where(LoreEntry.parent_entry_id == parent_entry_id)

	result = await session.execute(query)
	return list(result.scalars().all())


async def get_lore_entry(session: AsyncSession, entry_id: UUID, system_id: UUID, viewer_id: UUID) -> LoreEntry:
	entry = (
		await session.execute(
			select(LoreEntry)
			.options(lazyload("*"))
			.where(
				LoreEntry.id == entry_id,
				LoreEntry.system_id == system_id,
				LoreEntry.is_active.is_(True),
				or_(LoreEntry.visibility_scope == "public", LoreEntry.owner_id == viewer_id),
			)
		)
	).scalar_one_or_none()

	if entry is None:
		raise CatalogNotFound("Статья лора не найдена.")

	return entry


async def create_lore_entry(
	session: AsyncSession,
	system_id: UUID,
	owner_id: UUID,
	data: LoreEntryCreate,
) -> LoreEntry:
	await _reject_duplicate_slug(session, system_id, data.slug, exclude_id=None)

	if data.parent_entry_id is not None:
		await _load_parent(session, data.parent_entry_id, system_id, owner_id, child_id=None)

	entry = LoreEntry(
		system_id=system_id,
		owner_id=owner_id,
		title=data.title,
		slug=data.slug,
		content=data.content,
		entry_type=data.entry_type,
		parent_entry_id=data.parent_entry_id,
		tags_json=data.tags_json,
		is_homebrew=data.is_homebrew,
		visibility_scope=data.visibility_scope,
	)
	session.add(entry)
	await session.flush()
	await session.refresh(entry)
	return entry


async def update_lore_entry(
	session: AsyncSession,
	entry_id: UUID,
	system_id: UUID,
	owner_id: UUID,
	data: LoreEntryUpdate,
) -> LoreEntry:
	entry = await _get_owned_entry(session, entry_id, system_id, owner_id)
	changes = data.model_dump(exclude_unset=True)

	if not changes:
		return entry

	if "slug" in changes and changes["slug"] != entry.slug:
		await _reject_duplicate_slug(session, system_id, changes["slug"], exclude_id=entry_id)

	if "parent_entry_id" in changes:
		await _load_parent(session, changes["parent_entry_id"], system_id, owner_id, child_id=entry_id)

	for field, value in changes.items():
		setattr(entry, field, value)

	await session.flush()
	await session.refresh(entry)
	return entry


async def delete_lore_entry(session: AsyncSession, entry_id: UUID, system_id: UUID, owner_id: UUID) -> None:
	entry = await _get_owned_entry(session, entry_id, system_id, owner_id)
	entry.is_active = False
	await session.flush()


async def _get_owned_entry(
	session: AsyncSession,
	entry_id: UUID,
	system_id: UUID,
	owner_id: UUID,
) -> LoreEntry:
	entry = (
		await session.execute(
			select(LoreEntry)
			.options(lazyload("*"))
			.where(LoreEntry.id == entry_id, LoreEntry.system_id == system_id)
		)
	).scalar_one_or_none()

	if entry is None:
		raise CatalogNotFound("Статья лора не найдена.")

	if entry.owner_id != owner_id:
		raise CatalogConflict("Нет прав на изменение этой статьи лора.")

	return entry


async def _reject_duplicate_slug(session: AsyncSession, system_id: UUID, slug: str, *, exclude_id: UUID | None) -> None:
	"""Slug уникален в пределах системы (схемой индекс не задан)."""
	query = select(LoreEntry.id).where(LoreEntry.system_id == system_id, LoreEntry.slug == slug)

	if exclude_id is not None:
		query = query.where(LoreEntry.id != exclude_id)

	if (await session.execute(query.limit(1))).scalar_one_or_none() is not None:
		raise CatalogConflict("Статья лора с таким slug уже существует.")


async def _load_parent(
	session: AsyncSession,
	parent_id: UUID | None,
	system_id: UUID,
	actor_id: UUID,
	*,
	child_id: UUID | None,
) -> LoreEntry | None:
	"""Проверить родителя: та же система, доступен, не создаёт цикл."""
	if parent_id is None:
		return None

	if child_id is not None and parent_id == child_id:
		raise CatalogConflict("Статья не может быть собственной родительской.")

	parent = (
		await session.execute(
			select(LoreEntry)
			.options(lazyload("*"))
			.where(
				LoreEntry.id == parent_id,
				LoreEntry.system_id == system_id,
				LoreEntry.is_active.is_(True),
				or_(LoreEntry.visibility_scope == "public", LoreEntry.owner_id == actor_id),
			)
		)
	).scalar_one_or_none()

	if parent is None:
		raise CatalogNotFound("Родительская статья лора не найдена или недоступна.")

	# Обход предков нового родителя: если среди них окажется сама статья — цикл.
	current = parent
	child = child_id

	for _ in range(_MAX_DEPTH):
		if current.parent_entry_id is None:
			return parent

		if child is not None and current.parent_entry_id == child:
			raise CatalogConflict("Нельзя вложить статью в собственную потомку.")

		current = (
			await session.execute(
				select(LoreEntry)
				.options(lazyload("*"))
				.where(
					LoreEntry.id == current.parent_entry_id,
					LoreEntry.system_id == system_id,
					LoreEntry.is_active.is_(True),
				)
			)
		).scalar_one_or_none()

		if current is None:
			return parent

	raise CatalogConflict("Цепочка родительских статей слишком длинная.")
