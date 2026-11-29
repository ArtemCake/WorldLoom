# backend/app/modules/maps/services/audio_zone_service.py

"""CRUD пространственных аудиозон на карте."""

from __future__ import annotations

from uuid import UUID

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import lazyload

from backend.app.modules.maps import errors
from backend.app.modules.maps.models import SpatialAudioZone
from backend.app.modules.maps.schemas import AudioZoneCreate, AudioZoneUpdate
from backend.app.modules.maps.services.map_management_service import get_map


async def list_zones_for_map(
	session: AsyncSession,
	map_id: UUID,
	actor_id: UUID,
) -> list[SpatialAudioZone]:
	await get_map(session, map_id, actor_id)
	result = await session.execute(
		select(SpatialAudioZone)
		.options(lazyload("*"))
		.where(SpatialAudioZone.map_id == map_id)
		.order_by(SpatialAudioZone.created_at)
	)
	return list(result.scalars().all())


async def get_zone(
	session: AsyncSession,
	map_id: UUID,
	zone_id: UUID,
	actor_id: UUID,
) -> SpatialAudioZone:
	zone = (
		await session.execute(
			select(SpatialAudioZone)
			.options(lazyload("*"))
			.where(SpatialAudioZone.id == zone_id)
		)
	).scalar_one_or_none()

	if zone is None:
		raise errors.MapEntityNotFound("Аудиозона не найдена")

	await get_map(session, map_id, actor_id)

	if zone.map_id != map_id:
		raise errors.MapEntityNotFound("Аудиозона не найдена")

	return zone


async def create_zone(
	session: AsyncSession,
	map_id: UUID,
	creator_id: UUID,
	data: AudioZoneCreate,
) -> SpatialAudioZone:
	await get_map(session, map_id, creator_id)

	zone = SpatialAudioZone(
		map_id=map_id,
		creator_id=creator_id,
		geometry_geojson=data.geometry_geojson,
		sound_source_url=data.sound_source_url,
		volume_db=data.volume_db,
		falloff_curve=data.falloff_curve,
		max_distance=data.max_distance,
		acoustic_material=data.acoustic_material,
		is_looping=data.is_looping,
		is_muted_by_default=data.is_muted_by_default,
	)
	session.add(zone)
	await session.flush()
	await session.refresh(zone)
	return zone


async def update_zone(
	session: AsyncSession,
	map_id: UUID,
	zone_id: UUID,
	actor_id: UUID,
	data: AudioZoneUpdate,
) -> SpatialAudioZone:
	zone = await get_zone(session, map_id, zone_id, actor_id)
	changes = data.model_dump(exclude_unset=True)

	if not changes:
		return zone

	for field, value in changes.items():
		setattr(zone, field, value)

	await session.flush()
	await session.refresh(zone)
	return zone


async def delete_zone(
	session: AsyncSession,
	map_id: UUID,
	zone_id: UUID,
	actor_id: UUID,
) -> None:
	zone = await get_zone(session, map_id, zone_id, actor_id)
	await session.delete(zone)
	await session.flush()
