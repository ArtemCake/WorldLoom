# backend/app/modules/maps/services/scene_service.py

"""CRUD сцен на карте.

Сцена привязана к игре и карте. Доступ — только мастеру игры.

``GameScene.is_active`` — не soft-delete, а признак текущей сцены игры:
сцена создаётся неактивной и переключается через ``update_scene``.
Удаление сцены физическое и каскадное (токены и видимость уходят вместе).
"""

from __future__ import annotations

from uuid import UUID

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import lazyload

from backend.app.modules.maps import errors
from backend.app.modules.maps.map_scene_models import GameScene, SceneHexVisibility, SceneToken
from backend.app.modules.maps.scene_schemas import SceneCreate, SceneUpdate, SceneHexVisibilityUpdate, SceneTokenCreate, SceneTokenUpdate
from backend.app.modules.maps.services.map_management_service import get_map


async def list_scenes_for_map(
	session: AsyncSession,
	map_id: UUID,
	actor_id: UUID,
) -> list[GameScene]:
	await get_map(session, map_id, actor_id)
	result = await session.execute(
		select(GameScene)
		.options(lazyload("*"))
		.where(GameScene.map_id == map_id)
		.order_by(GameScene.created_at)
	)
	return list(result.scalars().all())


async def get_scene(
	session: AsyncSession,
	scene_id: UUID,
	actor_id: UUID,
	map_id: UUID | None = None,
) -> GameScene:
	"""Получить сцену мастера игры.

	``map_id`` проверяет контракт URL: сцена должна принадлежать карте из пути,
	иначе подмена идентификатора открыла бы сцену другой карты той же игры.
	"""
	query = select(GameScene).options(lazyload("*")).where(GameScene.id == scene_id)

	if map_id is not None:
		query = query.where(GameScene.map_id == map_id)

	scene = (await session.execute(query)).scalar_one_or_none()

	if scene is None:
		raise errors.MapEntityNotFound("Сцена не найдена")

	await get_map(session, scene.map_id, actor_id)
	return scene


async def create_scene(
	session: AsyncSession,
	map_id: UUID,
	actor_id: UUID,
	data: SceneCreate,
) -> GameScene:
	campaign_map = await get_map(session, map_id, actor_id)

	scene = GameScene(
		game_id=campaign_map.game_id,
		map_id=map_id,
		session_id=data.session_id,
		title=data.title,
		fog_settings_json=data.fog_settings_json,
		is_active=False,
	)
	session.add(scene)
	await session.flush()
	await session.refresh(scene)
	return scene


async def update_scene(
	session: AsyncSession,
	scene_id: UUID,
	actor_id: UUID,
	data: SceneUpdate,
	map_id: UUID | None = None,
) -> GameScene:
	scene = await get_scene(session, scene_id, actor_id, map_id)
	changes = data.model_dump(exclude_unset=True)

	if not changes:
		return scene

	for field, value in changes.items():
		setattr(scene, field, value)

	await session.flush()
	await session.refresh(scene)
	return scene


async def delete_scene(
	session: AsyncSession,
	scene_id: UUID,
	actor_id: UUID,
	map_id: UUID | None = None,
) -> None:
	scene = await get_scene(session, scene_id, actor_id, map_id)
	await session.delete(scene)
	await session.flush()


async def get_scene_hex_visibility(
	session: AsyncSession,
	scene_id: UUID,
	actor_id: UUID,
	map_id: UUID | None = None,
) -> list[SceneHexVisibility]:
	await get_scene(session, scene_id, actor_id, map_id)
	result = await session.execute(
		select(SceneHexVisibility)
		.options(lazyload("*"))
		.where(SceneHexVisibility.scene_id == scene_id)
	)
	return list(result.scalars().all())


async def update_scene_hex_visibility(
	session: AsyncSession,
	scene_id: UUID,
	hex_id: UUID,
	actor_id: UUID,
	data: SceneHexVisibilityUpdate,
	map_id: UUID | None = None,
) -> SceneHexVisibility:
	await get_scene(session, scene_id, actor_id, map_id)

	existing = (
		await session.execute(
			select(SceneHexVisibility)
			.where(
				SceneHexVisibility.scene_id == scene_id,
				SceneHexVisibility.hex_id == hex_id,
			)
		)
	).scalar_one_or_none()

	if existing is None:
		entry = SceneHexVisibility(
			scene_id=scene_id,
			hex_id=hex_id,
			is_visible_to_players=data.is_visible_to_players,
			explored_by_players=data.explored_by_players,
		)
		session.add(entry)
		await session.flush()
		await session.refresh(entry)
		return entry

	existing.is_visible_to_players = data.is_visible_to_players
	existing.explored_by_players = data.explored_by_players
	await session.flush()
	await session.refresh(existing)
	return existing


async def list_scene_tokens(
	session: AsyncSession,
	scene_id: UUID,
	actor_id: UUID,
	map_id: UUID | None = None,
) -> list[SceneToken]:
	await get_scene(session, scene_id, actor_id, map_id)
	result = await session.execute(
		select(SceneToken)
		.options(lazyload("*"))
		.where(SceneToken.scene_id == scene_id)
		.order_by(SceneToken.display_name)
	)
	return list(result.scalars().all())


async def create_scene_token(
	session: AsyncSession,
	scene_id: UUID,
	actor_id: UUID,
	data: SceneTokenCreate,
	map_id: UUID | None = None,
) -> SceneToken:
	await get_scene(session, scene_id, actor_id, map_id)

	token = SceneToken(
		scene_id=scene_id,
		owner_id=actor_id,
		character_sheet_id=data.character_sheet_id,
		npc_id=data.npc_id,
		image_url=data.image_url,
		display_name=data.display_name,
		grid_x=data.grid_x,
		grid_y=data.grid_y,
		elevation=data.elevation,
		hp_current=data.hp_current,
		hp_max=data.hp_max,
		is_visible_to_players=data.is_visible_to_players,
		controlled_by_ids=data.controlled_by_ids,
		vision_radius_cells=data.vision_radius_cells,
	)
	session.add(token)
	await session.flush()
	await session.refresh(token)
	return token


async def update_scene_token(
	session: AsyncSession,
	token_id: UUID,
	scene_id: UUID,
	actor_id: UUID,
	data: SceneTokenUpdate,
	map_id: UUID | None = None,
) -> SceneToken:
	await get_scene(session, scene_id, actor_id, map_id)

	token = (
		await session.execute(
			select(SceneToken)
			.where(SceneToken.id == token_id, SceneToken.scene_id == scene_id)
		)
	).scalar_one_or_none()

	if token is None:
		raise errors.MapEntityNotFound("Фишка сцены не найдена")

	for field, value in data.model_dump(exclude_unset=True).items():
		setattr(token, field, value)

	await session.flush()
	await session.refresh(token)
	return token


async def delete_scene_token(
	session: AsyncSession,
	token_id: UUID,
	scene_id: UUID,
	actor_id: UUID,
	map_id: UUID | None = None,
) -> None:
	await get_scene(session, scene_id, actor_id, map_id)

	token = (
		await session.execute(
			select(SceneToken)
			.where(SceneToken.id == token_id, SceneToken.scene_id == scene_id)
		)
	).scalar_one_or_none()

	if token is None:
		raise errors.MapEntityNotFound("Фишка сцены не найдена")

	await session.delete(token)
	await session.flush()
