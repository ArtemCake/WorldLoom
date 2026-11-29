# backend/app/modules/catalog/npc_service.py

"""Сервис каталога NPC и тегов.

Видимость: мастер/владелец системы видит все записи своей системы;
обычный пользователь видит публичные (visibility_scope = "public")
и собственные (owner_id = user_id).
"""

from __future__ import annotations

from uuid import UUID

from sqlalchemy import select, or_
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import lazyload, selectinload

from backend.app.modules.catalog.errors import CatalogConflict, CatalogNotFound
from backend.app.modules.catalog.models.worldbuilding import NPC, NPCTag
from backend.app.modules.catalog.npc_schemas import NPCCreate, NPCRead, NPCUpdate, NPCTagBrief
from backend.app.modules.catalog.npc_type_schemas import NPCTagCreate, NPCTagUpdate


def build_npc_read(npc: NPC, viewer_id: UUID) -> NPCRead:
	"""Собрать NPCRead с фильтрацией тегов «на выдачу» без мутации ORM-объекта."""
	read = NPCRead.model_validate(npc)
	read.tags = [
		NPCTagBrief.model_validate(tag)
		for tag in npc.tags
		if tag.visibility_scope == "public" or tag.owner_id == viewer_id
	]
	return read


async def list_npcs_for_system(
	session: AsyncSession,
	system_id: UUID,
	viewer_id: UUID,
	*,
	limit: int = 50,
	offset: int = 0,
) -> list[NPC]:
	query = (
		select(NPC)
		.options(lazyload("*"), selectinload(NPC.tags))
		.where(
			NPC.system_id == system_id,
			NPC.is_active.is_(True),
			or_(NPC.visibility_scope == "public", NPC.owner_id == viewer_id),
		)
		.order_by(NPC.name)
		.offset(offset)
		.limit(limit)
	)
	result = await session.execute(query)
	npcs = list(result.scalars().all())

	return npcs


async def get_npc(session: AsyncSession, npc_id: UUID, system_id: UUID, viewer_id: UUID) -> NPC:
	query = (
		select(NPC)
		.options(lazyload("*"), selectinload(NPC.tags))
		.where(
			NPC.id == npc_id,
			NPC.system_id == system_id,
			NPC.is_active.is_(True),
			or_(NPC.visibility_scope == "public", NPC.owner_id == viewer_id),
		)
	)
	npc = (await session.execute(query)).scalar_one_or_none()

	if npc is None:
		raise CatalogNotFound("NPC не найден.")

	return npc


async def create_npc(session: AsyncSession, system_id: UUID, owner_id: UUID, data: NPCCreate) -> NPC:
	tags = await _load_tags(session, system_id, owner_id, data.tag_ids)
	npc = NPC(
		system_id=system_id,
		owner_id=owner_id,
		name=data.name,
		description=data.description,
		level=data.level,
		alignment=data.alignment,
		armor_class=data.armor_class,
		hit_points=data.hit_points,
		ability_scores=data.ability_scores,
		saves_json=data.saves_json,
		skills_json=data.skills_json,
		creature_template_id=data.creature_template_id,
		lore_entry_id=data.lore_entry_id,
		is_homebrew=data.is_homebrew,
		visibility_scope=data.visibility_scope,
	)
	npc.tags = tags
	session.add(npc)
	await session.flush()
	await session.refresh(npc)
	return npc


async def update_npc(
	session: AsyncSession,
	npc_id: UUID,
	system_id: UUID,
	owner_id: UUID,
	data: NPCUpdate,
) -> NPC:
	npc = await _get_owned_npc(session, npc_id, system_id, owner_id, for_update=True)
	changes = data.model_dump(exclude_unset=True)
	tag_ids = changes.pop("tag_ids", None)

	if not changes and tag_ids is None:
		return npc

	for field, value in changes.items():
		setattr(npc, field, value)

	if tag_ids is not None:
		npc.tags = await _load_tags(session, system_id, owner_id, tag_ids)

	await session.flush()
	await session.refresh(npc)
	return npc


async def delete_npc(session: AsyncSession, npc_id: UUID, system_id: UUID, owner_id: UUID) -> None:
	npc = await _get_owned_npc(session, npc_id, system_id, owner_id, for_update=True)
	npc.is_active = False
	await session.flush()


async def _get_owned_npc(
	session: AsyncSession,
	npc_id: UUID,
	system_id: UUID,
	owner_id: UUID,
	*,
	for_update: bool = False,
) -> NPC:
	query = select(NPC).options(lazyload("*"), selectinload(NPC.tags)).where(
		NPC.id == npc_id,
		NPC.system_id == system_id,
	)

	if for_update:
		query = query.with_for_update().execution_options(populate_existing=True)

	npc = (await session.execute(query)).scalar_one_or_none()

	if npc is None:
		raise CatalogNotFound("NPC не найден.")

	if npc.owner_id != owner_id:
		raise CatalogConflict("Нет прав на изменение этого NPC.")

	return npc


async def _load_tags(
	session: AsyncSession,
	system_id: UUID,
	actor_id: UUID,
	tag_ids: list[UUID],
) -> list[NPCTag]:
	"""Загрузить теги по идентификаторам с проверкой системы и видимости.

	Пустой список допустим — он снимает все теги. Неизвестный, неактивный
	или чужой приватный тег отклоняется, чтобы не создавать висячие связи.
	"""
	if not tag_ids:
		return []

	unique_ids = list(dict.fromkeys(tag_ids))
	query = select(NPCTag).options(lazyload("*")).where(
		NPCTag.id.in_(unique_ids),
		NPCTag.system_id == system_id,
		NPCTag.is_active.is_(True),
		or_(NPCTag.visibility_scope == "public", NPCTag.owner_id == actor_id),
	)
	tags = list((await session.execute(query)).scalars().all())

	if len(tags) != len(unique_ids):
		raise CatalogNotFound("Тег NPC не найден или недоступен.")

	return tags


# --------------------------------------------------------------------------- #
#  NPC Tags
# --------------------------------------------------------------------------- #

async def list_npc_tags_for_system(
	session: AsyncSession,
	system_id: UUID,
	viewer_id: UUID,
) -> list[NPCTag]:
	query = (
		select(NPCTag)
		.options(lazyload("*"))
		.where(
			NPCTag.system_id == system_id,
			NPCTag.is_active.is_(True),
			or_(NPCTag.visibility_scope == "public", NPCTag.owner_id == viewer_id),
		)
		.order_by(NPCTag.name)
	)
	result = await session.execute(query)
	return list(result.scalars().all())


async def get_npc_tag(session: AsyncSession, tag_id: UUID, system_id: UUID, viewer_id: UUID) -> NPCTag:
	tag = (
		await session.execute(
			select(NPCTag).options(lazyload("*")).where(
				NPCTag.id == tag_id,
				NPCTag.system_id == system_id,
				or_(NPCTag.visibility_scope == "public", NPCTag.owner_id == viewer_id),
			)
		)
	).scalar_one_or_none()

	if tag is None:
		raise CatalogNotFound("Тег NPC не найден.")

	return tag


async def create_npc_tag(
	session: AsyncSession,
	system_id: UUID,
	owner_id: UUID,
	data: NPCTagCreate,
) -> NPCTag:
	existing = (
		await session.execute(
			select(NPCTag.id).where(NPCTag.slug == data.slug).limit(1)
		)
	).scalar_one_or_none()

	if existing is not None:
		raise CatalogConflict("Тег с таким slug уже существует.")

	tag = NPCTag(
		system_id=system_id,
		owner_id=owner_id,
		name=data.name,
		slug=data.slug,
		description=data.description,
		is_divine=data.is_divine,
		threat_level=data.threat_level,
		is_homebrew=data.is_homebrew,
		visibility_scope=data.visibility_scope,
	)
	session.add(tag)
	await session.flush()
	await session.refresh(tag)
	return tag


async def update_npc_tag(
	session: AsyncSession,
	tag_id: UUID,
	system_id: UUID,
	owner_id: UUID,
	data: NPCTagUpdate,
) -> NPCTag:
	tag = await _get_owned_tag(session, tag_id, system_id, owner_id, for_update=True)
	changes = data.model_dump(exclude_unset=True)

	if not changes:
		return tag

	if "slug" in changes and changes["slug"] != tag.slug:
		existing = (
			await session.execute(
				select(NPCTag.id).where(NPCTag.slug == changes["slug"], NPCTag.id != tag_id).limit(1)
			)
		).scalar_one_or_none()

		if existing is not None:
			raise CatalogConflict("Тег с таким slug уже существует.")

	for field, value in changes.items():
		setattr(tag, field, value)

	await session.flush()
	await session.refresh(tag)
	return tag


async def delete_npc_tag(session: AsyncSession, tag_id: UUID, system_id: UUID, owner_id: UUID) -> None:
	tag = await _get_owned_tag(session, tag_id, system_id, owner_id, for_update=True)
	tag.is_active = False
	await session.flush()


async def _get_owned_tag(
	session: AsyncSession,
	tag_id: UUID,
	system_id: UUID,
	owner_id: UUID,
	*,
	for_update: bool = False,
) -> NPCTag:
	query = select(NPCTag).options(lazyload("*")).where(
		NPCTag.id == tag_id,
		NPCTag.system_id == system_id,
	)

	if for_update:
		query = query.with_for_update().execution_options(populate_existing=True)

	tag = (await session.execute(query)).scalar_one_or_none()

	if tag is None:
		raise CatalogNotFound("Тег NPC не найден.")

	if tag.owner_id != owner_id:
		raise CatalogConflict("Нет прав на изменение этого тега.")

	return tag
