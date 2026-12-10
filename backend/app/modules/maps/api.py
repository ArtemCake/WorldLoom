"""HTTP API карт без подключения к рабочему приложению."""

from __future__ import annotations
import asyncio
import logging
from collections.abc import AsyncIterator
from pathlib import Path
from typing import Annotated
from uuid import UUID
from fastapi import APIRouter, Depends, File, Form, HTTPException, Request, Response, UploadFile
from pydantic import ValidationError
from sqlalchemy.ext.asyncio import AsyncSession
from backend.app.bootstrap import AppResources
from backend.app.modules.auth.dependencies import get_current_user
from backend.app.modules.maps.errors import MapCommitOutcomeUnknown
from backend.app.modules.maps.schemas import FogOfWarRecalcIn, FogOfWarRecalcOut, HexGridGenerateIn, MapCreate, MapDeletionRead
from backend.app.modules.maps.schemas import MapGameTargetIn, MapGridSettings, MapLayerRead, MapPreviewIn, MapRead, MapUpdate, MapVisibilitySettings
from backend.app.modules.maps.schemas import AudioZoneCreate, AudioZoneRead, AudioZoneUpdate
from backend.app.modules.maps.scene_schemas import (
    SceneClockAdvance,
    SceneClockRead,
    SceneClockSet,
    SceneCreate,
    SceneHexVisibilityRead,
    SceneHexVisibilityUpdate,
    SceneRead,
    SceneTokenCreate,
    SceneTokenRead,
    SceneTokenUpdate,
    SceneUpdate,
)
from backend.app.modules.maps.services import map_image_service as images
from backend.app.modules.maps.services import map_management_service as management
from backend.app.modules.maps.services import map_preview_service as previews
from backend.app.modules.maps.services import audio_zone_service as audio_zones
from backend.app.modules.maps.services import scene_clock_service as scene_clock
from backend.app.modules.maps.services import scene_service as scenes
from backend.app.modules.users.models.user import User
from backend.app.web.csrf import enforce_csrf
from backend.app.web.exception_handlers import MapErrorRoute
from backend.app.core.map_storage import get_map_images_root
from fastapi.responses import JSONResponse
from backend.app.modules.maps.services import map_hex_service as hexes



log = logging.getLogger(__name__)

router = APIRouter(prefix="/maps", tags=["maps"], route_class=MapErrorRoute)
WRITE_DEPENDENCIES = [Depends(enforce_csrf)]


def _get_resources(request: Request) -> AppResources:
	resources = getattr(request.app.state, "resources", None)

	if not isinstance(resources, AppResources):
		raise RuntimeError("Ресурсы приложения не подключены")

	return resources

async def _get_actor_id(user: User = Depends(get_current_user)) -> UUID:
	"""Не передавать ORM-пользователя в отдельную сессию операции."""
	return user.id

async def _get_operation_session(request: Request) -> AsyncIterator[AsyncSession]:
	"""Выдать сессию, отдельную от сессии проверки авторизации."""
	resources = _get_resources(request)

	async with resources.database.session() as session:
		yield session

def _get_image_root(request: Request) -> Path:
	"""Определить общий корень изображений для операций API карт."""
	return get_map_images_root(_get_resources(request).settings)

def _get_image_limits(request: Request) -> images.ImageLimits:
	settings = _get_resources(request).settings
	return images.ImageLimits(
		max_bytes=settings.MAP_IMAGE_MAX_BYTES,
		max_side=settings.MAP_IMAGE_MAX_SIDE,
		max_pixels=settings.MAP_IMAGE_MAX_PIXELS,
	)

def _validate_grid_settings(value: dict | None) -> None:
	"""Проверить пользовательские настройки до обращения к изменяющему сервису."""
	if value is None:
		return

	try:
		MapGridSettings.model_validate(value)

		if "visibility" in value:
			MapVisibilitySettings.model_validate(value["visibility"])
	except ValidationError:
		raise HTTPException(status_code=422, detail="Некорректные настройки сетки или видимости") from None

def _validate_update(data: MapUpdate) -> None:
	"""Не передавать явный null в обязательные поля сохранённой карты."""
	required_values = ("title", "grid_settings_json", "fog_of_war_enabled", "lighting_model")

	for name in required_values:
		if name in data.model_fields_set and getattr(data, name) is None:
			raise HTTPException(status_code=422, detail=f"Поле {name} не может быть null")

	_validate_grid_settings(data.grid_settings_json)

async def _commit_operation(session: AsyncSession) -> None:
	"""Зафиксировать внешнюю транзакцию, дождавшись результата при отмене."""
	task = asyncio.create_task(session.commit())
	cancelled = False

	while True:
		try:
			await asyncio.shield(task)
			break
		except asyncio.CancelledError:
			if task.cancelled():
				raise

			cancelled = True
		except Exception as error:
			log.error("Результат фиксации операции с картой не подтверждён. Тип ошибки: %s", type(error).__name__)
			raise MapCommitOutcomeUnknown("Результат сохранения операции не подтверждён") from error

	if cancelled:
		raise asyncio.CancelledError()


ActorId = Annotated[UUID, Depends(_get_actor_id)]
OperationSession = Annotated[AsyncSession, Depends(_get_operation_session)]
ImageRoot = Annotated[Path, Depends(_get_image_root)]
ImageLimits = Annotated[images.ImageLimits, Depends(_get_image_limits)]


@router.post("", response_model=MapRead, operation_id="createMap", dependencies=WRITE_DEPENDENCIES)
async def create_map(data: MapCreate, actor_id: ActorId, session: OperationSession, root: ImageRoot, limits: ImageLimits) -> MapRead:
	_validate_grid_settings(data.grid_settings_json)
	campaign_map = await management.create_map(session, actor_id, data, root=root, limits=limits)
	return MapRead.model_validate(campaign_map)

@router.post("/upload", response_model=MapRead, operation_id="createMapWithImage", dependencies=WRITE_DEPENDENCIES)
async def create_map_with_image(
		actor_id: ActorId, session: OperationSession, root: ImageRoot, limits: ImageLimits,
		game_id: UUID = Form(...), title: str = Form(..., min_length=1, max_length=255),
		fog_of_war_enabled: bool = Form(True), show_grid: bool = Form(True),
		rows: int = Form(20, ge=1, le=200), cols: int = Form(20, ge=1, le=200),
		background_image: UploadFile | None = File(None)) -> MapRead:
	data = MapCreate(
		game_id=game_id,
		title=title,
		map_type="image_upload",
		grid_settings_json={"rows": rows, "cols": cols, "show_grid": show_grid},
		fog_of_war_enabled=fog_of_war_enabled,
		lighting_model="basic",
	)
	campaign_map = await management.create_map(
		session, actor_id, data, root=root, limits=limits, background_image=background_image,
	)
	return MapRead.model_validate(campaign_map)

@router.post("/preview", operation_id="previewMapVisibility", dependencies=WRITE_DEPENDENCIES)
async def preview_map_visibility(payload: MapPreviewIn, actor_id: ActorId, session: OperationSession) -> dict:
	return await previews.preview(session, actor_id, payload)

@router.get("/by-game/{game_id}", response_model=list[MapRead], operation_id="listMapsForGame")
async def list_maps_for_game(game_id: UUID, actor_id: ActorId, session: OperationSession) -> list[MapRead]:
	campaign_maps = await management.list_maps_for_game(session, game_id, actor_id)
	return [MapRead.model_validate(campaign_map) for campaign_map in campaign_maps]

@router.get("/{map_id}/background", response_class=Response, operation_id="getMapBackground")
async def get_map_background(map_id: UUID, actor_id: ActorId, session: OperationSession, root: ImageRoot) -> Response:
	contents = await management.read_map_background(session, map_id, actor_id, root=root)
	return Response(
		content=contents,
		media_type="image/png",
		headers={"Cache-Control": "private, no-store", "X-Content-Type-Options": "nosniff"},
	)

@router.get("/{map_id:uuid}", response_model=MapRead, operation_id="getMap")
async def get_map(map_id: UUID, actor_id: ActorId, session: OperationSession) -> MapRead:
	campaign_map = await management.get_map(session, map_id, actor_id)
	return MapRead.model_validate(campaign_map)

@router.patch("/{map_id}/upload", response_model=MapRead, operation_id="updateMapWithImage", dependencies=WRITE_DEPENDENCIES)
async def update_map_with_image(map_id: UUID, actor_id: ActorId, session: OperationSession, root: ImageRoot, limits: ImageLimits,
		title: str = Form(..., min_length=1, max_length=255), fog_of_war_enabled: bool = Form(...),
		background_image: UploadFile | None = File(None)) -> MapRead:
	data = MapUpdate(title=title, fog_of_war_enabled=fog_of_war_enabled)
	campaign_map = await management.update_map(
		session, map_id, actor_id, data, root=root, limits=limits, background_image=background_image,
	)
	return MapRead.model_validate(campaign_map)

@router.patch("/{map_id}", response_model=MapRead, operation_id="updateMap", dependencies=WRITE_DEPENDENCIES)
async def update_map(map_id: UUID, data: MapUpdate, actor_id: ActorId, session: OperationSession, root: ImageRoot, limits: ImageLimits) -> MapRead:
	_validate_update(data)
	campaign_map = await management.update_map(session, map_id, actor_id, data, root=root, limits=limits)
	return MapRead.model_validate(campaign_map)

@router.post("/{map_id}/activate", response_model=MapRead, operation_id="activateMap", dependencies=WRITE_DEPENDENCIES)
async def activate_map(map_id: UUID, actor_id: ActorId, session: OperationSession) -> MapRead:
	campaign_map = await management.set_map_activity(session, map_id, actor_id, active=True)
	await _commit_operation(session)
	await session.refresh(campaign_map)
	return MapRead.model_validate(campaign_map)

@router.post("/{map_id}/deactivate", response_model=MapRead, operation_id="deactivateMap", dependencies=WRITE_DEPENDENCIES)
async def deactivate_map(map_id: UUID, actor_id: ActorId, session: OperationSession) -> MapRead:
	campaign_map = await management.set_map_activity(session, map_id, actor_id, active=False)
	await _commit_operation(session)
	await session.refresh(campaign_map)
	return MapRead.model_validate(campaign_map)

@router.post("/{map_id}/copy", response_model=MapRead, status_code=201, operation_id="copyMap", dependencies=WRITE_DEPENDENCIES)
async def copy_map(map_id: UUID, payload: MapGameTargetIn, actor_id: ActorId, session: OperationSession, root: ImageRoot) -> MapRead:
	campaign_map = await management.copy_map(
		session, map_id, actor_id, payload.source_game_id, payload.target_game_id, root=root,
	)
	return MapRead.model_validate(campaign_map)

@router.post("/{map_id}/move", response_model=MapRead, operation_id="moveMap", dependencies=WRITE_DEPENDENCIES)
async def move_map(map_id: UUID, payload: MapGameTargetIn, actor_id: ActorId, session: OperationSession, root: ImageRoot) -> MapRead:
	campaign_map = await management.move_map(
		session, map_id, actor_id, payload.source_game_id, payload.target_game_id, root=root,
	)
	return MapRead.model_validate(campaign_map)

@router.delete("/{map_id}", response_model=MapDeletionRead, operation_id="deleteMap", dependencies=WRITE_DEPENDENCIES)
async def delete_map(map_id: UUID, actor_id: ActorId, session: OperationSession, root: ImageRoot) -> MapDeletionRead:
	job = await management.stage_map_deletion(session, map_id, actor_id, root=root)
	cleanup_complete = job.cleanup_complete
	await _commit_operation(session)
	return MapDeletionRead(map_id=map_id, deleted=True, cleanup_complete=cleanup_complete)

@router.post("/{map_id}/cleanup", response_model=MapDeletionRead, operation_id="finishMapDeletionCleanup", dependencies=WRITE_DEPENDENCIES)
async def finish_map_deletion_cleanup(map_id: UUID, actor_id: ActorId, session: OperationSession, root: ImageRoot) -> MapDeletionRead:
	await management.finish_map_deletion_cleanup(session, map_id, actor_id, root=root)
	await _commit_operation(session)
	return MapDeletionRead(map_id=map_id, deleted=True, cleanup_complete=True)

@router.post("/{map_id}/hex-grid", response_model=MapLayerRead, operation_id="generateHexGrid", dependencies=WRITE_DEPENDENCIES)
async def generate_hex_grid(map_id: UUID, payload: HexGridGenerateIn, actor_id: ActorId, session: OperationSession) -> MapLayerRead:
	layer = await management.generate_hex_grid(session, map_id, actor_id, payload.rows, payload.cols)
	return MapLayerRead.model_validate(layer)

@router.post("/{map_id}/fog-of-war/recalc", response_model=FogOfWarRecalcOut, operation_id="recalcFogOfWar", dependencies=WRITE_DEPENDENCIES)
async def recalc_fog_of_war(map_id: UUID, payload: FogOfWarRecalcIn, actor_id: ActorId, session: OperationSession) -> FogOfWarRecalcOut:
	visible_ids = await management.recalc_fog_of_war(session, map_id, actor_id, payload.viewer_token_ids)
	return FogOfWarRecalcOut(visible_hex_ids=sorted(visible_ids))

@router.get("/{map_id}/hex-grid", response_class=JSONResponse, operation_id="getMapHexGrid")
async def get_map_hex_grid(map_id: UUID, actor_id: ActorId, session: OperationSession) -> JSONResponse:
	"""Прочитать идентификаторы и координаты гексов после проверки прав мастера."""
	await management.get_map(session, map_id, actor_id)
	state = await hexes.load_hex_grid(session, map_id)

	cells = [
		{
			"id": str(cell.id),
			"col": cell.axial_q + (cell.axial_r - (cell.axial_r & 1)) // 2,
			"row": cell.axial_r,
			"is_visible_to_players": cell.is_visible_to_players,
			"explored_by_players": cell.explored_by_players,
		}
		for cell in state.hexes
	]

	return JSONResponse(
		content={"map_id": str(map_id), "cells": cells},
		headers={"Cache-Control": "private, no-store"},
	)


# --------------------------------------------------------------------------- #
#  Пространственные аудиозоны
# --------------------------------------------------------------------------- #

@router.get("/{map_id}/audio-zones", response_model=list[AudioZoneRead], operation_id="listAudioZones")
async def list_audio_zones(map_id: UUID, actor_id: ActorId, session: OperationSession) -> list[AudioZoneRead]:
	zones = await audio_zones.list_zones_for_map(session, map_id, actor_id)
	return [AudioZoneRead.model_validate(zone) for zone in zones]


@router.post("/{map_id}/audio-zones", response_model=AudioZoneRead, status_code=201,
	operation_id="createAudioZone", dependencies=WRITE_DEPENDENCIES)
async def create_audio_zone(map_id: UUID, data: AudioZoneCreate, actor_id: ActorId, session: OperationSession) -> AudioZoneRead:
	zone = await audio_zones.create_zone(session, map_id, actor_id, data)
	return AudioZoneRead.model_validate(zone)


@router.get("/{map_id}/audio-zones/{zone_id}", response_model=AudioZoneRead, operation_id="getAudioZone")
async def get_audio_zone(map_id: UUID, zone_id: UUID, actor_id: ActorId, session: OperationSession) -> AudioZoneRead:
	zone = await audio_zones.get_zone(session, map_id, zone_id, actor_id)
	return AudioZoneRead.model_validate(zone)


@router.patch("/{map_id}/audio-zones/{zone_id}", response_model=AudioZoneRead,
	operation_id="updateAudioZone", dependencies=WRITE_DEPENDENCIES)
async def update_audio_zone(map_id: UUID, zone_id: UUID, data: AudioZoneUpdate, actor_id: ActorId,
		session: OperationSession) -> AudioZoneRead:
	zone = await audio_zones.update_zone(session, map_id, zone_id, actor_id, data)
	return AudioZoneRead.model_validate(zone)


@router.delete("/{map_id}/audio-zones/{zone_id}", status_code=204,
	operation_id="deleteAudioZone", dependencies=WRITE_DEPENDENCIES)
async def delete_audio_zone(map_id: UUID, zone_id: UUID, actor_id: ActorId, session: OperationSession) -> Response:
	await audio_zones.delete_zone(session, map_id, zone_id, actor_id)
	return Response(status_code=204)


# --------------------------------------------------------------------------- #
#  Сцены
# --------------------------------------------------------------------------- #

@router.get("/{map_id}/scenes", response_model=list[SceneRead], operation_id="listScenes")
async def list_scenes(map_id: UUID, actor_id: ActorId, session: OperationSession) -> list[SceneRead]:
	items = await scenes.list_scenes_for_map(session, map_id, actor_id)
	return [SceneRead.model_validate(item) for item in items]


@router.post("/{map_id}/scenes", response_model=SceneRead, status_code=201,
	operation_id="createScene", dependencies=WRITE_DEPENDENCIES)
async def create_scene(map_id: UUID, data: SceneCreate, actor_id: ActorId, session: OperationSession) -> SceneRead:
	scene = await scenes.create_scene(session, map_id, actor_id, data)
	return SceneRead.model_validate(scene)


@router.get("/{map_id}/scenes/{scene_id}", response_model=SceneRead, operation_id="getScene")
async def get_scene(map_id: UUID, scene_id: UUID, actor_id: ActorId, session: OperationSession) -> SceneRead:
	scene = await scenes.get_scene(session, scene_id, actor_id, map_id)
	return SceneRead.model_validate(scene)


@router.patch("/{map_id}/scenes/{scene_id}", response_model=SceneRead,
	operation_id="updateScene", dependencies=WRITE_DEPENDENCIES)
async def update_scene(map_id: UUID, scene_id: UUID, data: SceneUpdate, actor_id: ActorId,
		session: OperationSession) -> SceneRead:
	scene = await scenes.update_scene(session, scene_id, actor_id, data, map_id)
	return SceneRead.model_validate(scene)


@router.delete("/{map_id}/scenes/{scene_id}", status_code=204,
	operation_id="deleteScene", dependencies=WRITE_DEPENDENCIES)
async def delete_scene(map_id: UUID, scene_id: UUID, actor_id: ActorId, session: OperationSession) -> Response:
	await scenes.delete_scene(session, scene_id, actor_id, map_id)
	return Response(status_code=204)


@router.get("/{map_id}/scenes/{scene_id}/hex-visibility",
	response_model=list[SceneHexVisibilityRead], operation_id="listSceneHexVisibility")
async def list_scene_hex_visibility(map_id: UUID, scene_id: UUID, actor_id: ActorId,
		session: OperationSession) -> list[SceneHexVisibilityRead]:
	items = await scenes.get_scene_hex_visibility(session, scene_id, actor_id, map_id)
	return [SceneHexVisibilityRead.model_validate(item) for item in items]


@router.put("/{map_id}/scenes/{scene_id}/hex-visibility/{hex_id}",
	response_model=SceneHexVisibilityRead, operation_id="updateSceneHexVisibility",
	dependencies=WRITE_DEPENDENCIES)
async def update_scene_hex_visibility(map_id: UUID, scene_id: UUID, hex_id: UUID,
		data: SceneHexVisibilityUpdate, actor_id: ActorId, session: OperationSession) -> SceneHexVisibilityRead:
	entry = await scenes.update_scene_hex_visibility(session, scene_id, hex_id, actor_id, data, map_id)
	return SceneHexVisibilityRead.model_validate(entry)


@router.get("/{map_id}/scenes/{scene_id}/tokens", response_model=list[SceneTokenRead],
	operation_id="listSceneTokens")
async def list_scene_tokens(map_id: UUID, scene_id: UUID, actor_id: ActorId,
		session: OperationSession) -> list[SceneTokenRead]:
	items = await scenes.list_scene_tokens(session, scene_id, actor_id, map_id)
	return [SceneTokenRead.model_validate(item) for item in items]


@router.post("/{map_id}/scenes/{scene_id}/tokens", response_model=SceneTokenRead, status_code=201,
	operation_id="createSceneToken", dependencies=WRITE_DEPENDENCIES)
async def create_scene_token(map_id: UUID, scene_id: UUID, data: SceneTokenCreate,
		actor_id: ActorId, session: OperationSession) -> SceneTokenRead:
	token = await scenes.create_scene_token(session, scene_id, actor_id, data, map_id)
	return SceneTokenRead.model_validate(token)


@router.patch("/{map_id}/scenes/{scene_id}/tokens/{token_id}", response_model=SceneTokenRead,
	operation_id="updateSceneToken", dependencies=WRITE_DEPENDENCIES)
async def update_scene_token(map_id: UUID, scene_id: UUID, token_id: UUID, data: SceneTokenUpdate,
		actor_id: ActorId, session: OperationSession) -> SceneTokenRead:
	token = await scenes.update_scene_token(session, token_id, scene_id, actor_id, data, map_id)
	return SceneTokenRead.model_validate(token)


@router.delete("/{map_id}/scenes/{scene_id}/tokens/{token_id}", status_code=204,
	operation_id="deleteSceneToken", dependencies=WRITE_DEPENDENCIES)
async def delete_scene_token(map_id: UUID, scene_id: UUID, token_id: UUID, actor_id: ActorId,
		session: OperationSession) -> Response:
	await scenes.delete_scene_token(session, token_id, scene_id, actor_id, map_id)
	return Response(status_code=204)


# --------------------------------------------------------------------------- #
#  Шкала времени сцены (ТЗ §6.4)
# --------------------------------------------------------------------------- #

@router.get("/{map_id}/scenes/{scene_id}/clock", response_model=SceneClockRead,
	operation_id="getSceneClock")
async def get_scene_clock(map_id: UUID, scene_id: UUID, actor_id: ActorId,
		session: OperationSession) -> SceneClockRead:
	clock = await scene_clock.read_scene_clock(session, scene_id, actor_id, map_id)

	if clock is None:
		return SceneClockRead(
			scene_id=scene_id,
			elapsed_seconds=0,
			last_reason=None,
			updated_by=None,
			updated_at=None,
		)

	return SceneClockRead.model_validate(clock)


@router.post("/{map_id}/scenes/{scene_id}/clock/advance", response_model=SceneClockRead,
	operation_id="advanceSceneClock", dependencies=WRITE_DEPENDENCIES)
async def advance_scene_clock(map_id: UUID, scene_id: UUID, data: SceneClockAdvance,
		actor_id: ActorId, session: OperationSession) -> SceneClockRead:
	clock = await scene_clock.advance_scene_clock(session, scene_id, actor_id, data, map_id)
	return SceneClockRead.model_validate(clock)


@router.put("/{map_id}/scenes/{scene_id}/clock", response_model=SceneClockRead,
	operation_id="setSceneClock", dependencies=WRITE_DEPENDENCIES)
async def set_scene_clock(map_id: UUID, scene_id: UUID, data: SceneClockSet,
		actor_id: ActorId, session: OperationSession) -> SceneClockRead:
	clock = await scene_clock.set_scene_clock(session, scene_id, actor_id, data, map_id)
	return SceneClockRead.model_validate(clock)