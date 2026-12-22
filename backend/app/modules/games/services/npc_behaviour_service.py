# backend/app/modules/games/services/npc_behaviour_service.py

"""Поведение НПС в игре (ТЗ §6.4, ПР-18).

Требования, которые обеспечивает этот модуль:

* режимы «вручную» и «автоматически» переключаются без сброса: маршрут, цель
  и память НПС не меняются при переключении режима;
* НПС действует только в рамках собственного зрения: восприятие считается
  от его токена и его радиуса, чужие радиусы обзора и полное состояние игры
  не читаются и не передаются;
* при утрате цели сохраняется её последняя известная позиция, состояние
  переходит в ``target_lost``, а само решение — в запасное поведение или
  ожидание мастера;
* настройка поведения и его чтение — только для мастера игры.

Шаг автоматики только принимает решение и фиксирует память. Перемещение
токена выполняет мастер: автоматика не двигает чужие и свои фишки молча.

Выполняет flush, но не commit и не rollback.
"""

from __future__ import annotations
from dataclasses import dataclass
from datetime import datetime, timezone
from uuid import UUID

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import lazyload

from backend.app.modules.catalog.models.worldbuilding import NPC
from backend.app.modules.games import errors
from backend.app.modules.games.models.lobby import Game, Session as GameSession
from backend.app.modules.games.models.npc_behaviour import GameNpcBehaviour
from backend.app.modules.games.models.npc_knowledge import GameNpcKnowledge
from backend.app.modules.games.schemas.npc_behaviour import (MAX_KNOWLEDGE_PER_NPC,
	NpcBehaviourCreate, NpcBehaviourUpdate, NpcKnowledgeCreate, NpcPerceivedToken,
	NpcPerceptionRead)
from backend.app.modules.games.services import game_state_access as access
from backend.app.modules.maps.errors import MapStateConflict
from backend.app.modules.maps.geometry.hex_geometry import (VisibilityCell, axial_distance,
	has_line_of_sight, offset_to_axial_oddr)
from backend.app.modules.maps.map_scene_models import GameScene, SceneToken
from backend.app.modules.maps.models import CampaignMap
from backend.app.modules.maps.schemas import MapVisibilitySettings
from backend.app.modules.maps.services.map_hex_service import (get_visibility_settings,
	load_hex_grid, make_visibility_cells)

#: Предел числа токенов, о которых сообщает снимок восприятия.
MAX_PERCEIVED_TOKENS = 200

#: Предел сообщений мастера, которые попадают в контекст шага НПС.
MAX_STEP_MESSAGES = 20


@dataclass(frozen=True)
class _SceneContext:
	"""Сцена и её карта, прочитанные только для одного НПС."""

	scene: GameScene | None
	campaign_map: CampaignMap | None
	hexes: list
	settings: MapVisibilitySettings | None


@dataclass(frozen=True)
class _Perception:
	"""Собственное восприятие НПС: его зрение, слух, радиусы и обзор.

	``senses`` идёт параллельно ``tokens``: "sight" для увиденного, "hearing"
	для услышанного. Услышанный токен сообщает только направление шума, его
	состояние НПС не получает.
	"""

	available: bool
	reason: str | None
	scene_id: UUID | None
	npc_token: SceneToken | None
	radius: int
	tokens: tuple[SceneToken, ...]
	distances: tuple[int, ...]
	senses: tuple[str, ...] = ()
	hearing_radius: int = 0


async def _require_master(session: AsyncSession, game_id: UUID, actor_id: UUID, *, lock: bool = False) -> Game:
	"""Игра мастера с блокировкой: настройка поведения меняет правила игры."""
	access.require_clean_session(session)
	statement = (
		select(Game)
		.where(Game.id == game_id)
		.options(lazyload("*"))
		.execution_options(populate_existing=True)
	)

	if lock:
		statement = statement.with_for_update()

	game = (await session.execute(statement)).scalar_one_or_none()

	if game is None:
		raise errors.GameNotFound("Игра не найдена")

	if game.master_id != actor_id:
		raise errors.GameAccessDenied("Для операции нужны права мастера игры")

	return game


async def _require_npc(session: AsyncSession, npc_id: UUID) -> None:
	"""НПС должен существовать и быть видимым: иначе поведение висит на пустоте."""
	found = (
		await session.execute(
			select(NPC.id).where(NPC.id == npc_id, NPC.is_active.is_(True))
		)
	).scalar_one_or_none()

	if found is None:
		raise errors.InvalidGameInput("НПС не найден")


async def _get_behaviour(session: AsyncSession, game_id: UUID, npc_id: UUID, *, lock: bool = False) -> GameNpcBehaviour | None:
	statement = (
		select(GameNpcBehaviour)
		.where(GameNpcBehaviour.game_id == game_id, GameNpcBehaviour.npc_id == npc_id)
		.options(lazyload("*"))
		.execution_options(populate_existing=True)
	)

	if lock:
		statement = statement.with_for_update()

	return (await session.execute(statement)).scalar_one_or_none()


async def _scene_of(session: AsyncSession, scene_id: UUID | None, game_id: UUID) -> GameScene | None:
	"""Сцена игры по идентификатору; чужая сцена не принимается."""
	if scene_id is None:
		return None

	scene = (
		await session.execute(
			select(GameScene)
			.where(GameScene.id == scene_id, GameScene.game_id == game_id)
			.options(lazyload("*"))
			.execution_options(populate_existing=True)
		)
	).scalar_one_or_none()

	if scene is None:
		raise errors.InvalidGameInput("Сцена не найдена в этой игре")

	return scene


async def _find_scene_with_npc(session: AsyncSession, game_id: UUID, npc_id: UUID) -> UUID | None:
	"""Сцена игры, где НПС реально стоит; активная предпочтительна."""
	return (
		await session.execute(
			select(GameScene.id)
			.join(SceneToken, SceneToken.scene_id == GameScene.id)
			.where(GameScene.game_id == game_id, SceneToken.npc_id == npc_id)
			.order_by(GameScene.is_active.desc(), GameScene.created_at, GameScene.id)
			.limit(1)
		)
	).scalar_one_or_none()


async def _scene_tokens(session: AsyncSession, scene_id: UUID) -> list[SceneToken]:
	result = await session.execute(
		select(SceneToken)
		.where(SceneToken.scene_id == scene_id)
		.options(lazyload("*"))
		.order_by(SceneToken.display_name.nulls_last(), SceneToken.id)
	)
	return list(result.scalars().all())


async def _load_context(session: AsyncSession, behaviour: GameNpcBehaviour) -> _SceneContext:
	"""Прочитать сцену и её сетку. Без сцены автоматика не действует."""
	scene = await _scene_of(session, behaviour.scene_id, behaviour.game_id)

	if scene is None:
		return _SceneContext(scene=None, campaign_map=None, hexes=[], settings=None)

	campaign_map = (
		await session.execute(
			select(CampaignMap)
			.where(CampaignMap.id == scene.map_id)
			.options(lazyload("*"))
			.execution_options(populate_existing=True)
		)
	).scalar_one_or_none()

	if campaign_map is None:
		return _SceneContext(scene=scene, campaign_map=None, hexes=[], settings=None)

	state = await load_hex_grid(session, campaign_map.id)
	return _SceneContext(
		scene=scene,
		campaign_map=campaign_map,
		hexes=state.hexes,
		settings=get_visibility_settings(campaign_map),
	)


def _npc_token(tokens: list[SceneToken], npc_id: UUID) -> SceneToken | None:
	for token in tokens:
		if token.npc_id == npc_id:
			return token

	return None


async def _perceive(session: AsyncSession, behaviour: GameNpcBehaviour) -> _Perception:
	"""Собственное восприятие НПС: его координаты, его радиус, его обзор.

	Чужие токены и чужие радиусы обзора не используются: НПС не получает
	полного состояния игры. Возвращает только публичные поля снимка.
	"""
	radius = behaviour.perception_radius
	hearing = behaviour.hearing_radius

	if isinstance(radius, bool) or not isinstance(radius, int) or radius < 0:
		raise errors.InvalidGameInput("Радиус зрения НПС задан неверно")

	if isinstance(hearing, bool) or not isinstance(hearing, int) or hearing < 0:
		raise errors.InvalidGameInput("Радиус слуха НПС задан неверно")

	if behaviour.scene_id is None:
		return _Perception(False, "not_placed", None, None, radius, (), (), (), hearing)

	tokens = await _scene_tokens(session, behaviour.scene_id)
	npc_token = _npc_token(tokens, behaviour.npc_id)

	if npc_token is None:
		return _Perception(False, "not_placed", behaviour.scene_id, None, radius, (), (), (), hearing)

	try:
		context = await _load_context(session, behaviour)
		cells: dict[tuple[int, int], VisibilityCell] = {}

		if context.campaign_map is not None and context.hexes:
			cells = make_visibility_cells(context.hexes, context.settings)
	except MapStateConflict as exc:
		# Сетка карты в несогласованном состоянии: НПС остаётся без восприятия.
		raise errors.GameStateConflict(str(exc)) from exc

	if not cells:
		return _Perception(False, "no_grid", behaviour.scene_id, npc_token, radius, (), (), (), hearing)

	settings = context.settings
	origin = offset_to_axial_oddr(npc_token.grid_x, npc_token.grid_y)

	if origin not in cells:
		return _Perception(False, "outside_grid", behaviour.scene_id, npc_token, radius, (), (), (), hearing)

	found: list[SceneToken] = []
	distances: list[int] = []
	senses: list[str] = []

	for token in tokens:
		if token.id == npc_token.id:
			continue

		coordinate = offset_to_axial_oddr(token.grid_x, token.grid_y)
		span = _axial_distance_or_none(
			origin, coordinate, cells, radius,
			settings.line_of_sight, settings.use_elevation,
		)

		if span is not None:
			found.append(token)
			distances.append(span)
			senses.append("sight")
		elif hearing > 0:
			# Слух не проверяет линию видимости и не раскрывает состояние:
			# НПС узнаёт только, что рядом шумят, и на каком расстоянии.
			heard = axial_distance(origin, coordinate) if coordinate in cells else None

			if heard is None or heard > hearing:
				continue

			found.append(token)
			distances.append(heard)
			senses.append("hearing")

		if len(found) >= MAX_PERCEIVED_TOKENS:
			break

	return _Perception(
		True,
		None,
		behaviour.scene_id,
		npc_token,
		radius,
		tuple(found),
		tuple(distances),
		tuple(senses),
		hearing,
	)


def _axial_distance_or_none(origin: tuple[int, int], coordinate: tuple[int, int],
	cells: dict[tuple[int, int], VisibilityCell], radius: int, use_line_of_sight: bool, use_elevation: bool) -> int | None:
	"""Расстояние до цели или None, если цель вне зрения НПС."""
	if coordinate not in cells:
		return None

	span = axial_distance(origin, coordinate)

	if span > radius:
		return None

	if use_line_of_sight and not has_line_of_sight(origin, coordinate, cells, use_elevation=use_elevation):
		return None

	return span


def _perception_view(perception: _Perception) -> NpcPerceptionRead:
	"""Снимок восприятия без закрытых деталей чужих фишек."""
	if not perception.available:
		return NpcPerceptionRead(
			available=False,
			reason=perception.reason,
			scene_id=perception.scene_id,
			npc_token_id=perception.npc_token.id if perception.npc_token is not None else None,
			radius=perception.radius,
			hearing_radius=perception.hearing_radius,
		)

	tokens = [
		NpcPerceivedToken(
			token_id=token.id,
			display_name=token.display_name,
			grid_x=token.grid_x,
			grid_y=token.grid_y,
			distance=distance,
			sense=sense,
		)
		for token, distance, sense in zip(
			perception.tokens, perception.distances, _senses(perception), strict=True,
		)
	]
	return NpcPerceptionRead(
		available=True,
		scene_id=perception.scene_id,
		npc_token_id=perception.npc_token.id if perception.npc_token is not None else None,
		radius=perception.radius,
		hearing_radius=perception.hearing_radius,
		tokens=tokens,
	)


def _senses(perception: _Perception) -> tuple[str, ...]:
	"""Ощущения по токенам; при отсутствии разметки всё считается зрением."""
	if len(perception.senses) == len(perception.tokens):
		return perception.senses

	return ("sight",) * len(perception.tokens)


def _route_points(behaviour: GameNpcBehaviour) -> list[tuple[int, int]]:
	points = []

	for entry in behaviour.route_json or []:
		if not isinstance(entry, dict):
			continue

		x, y = entry.get("grid_x"), entry.get("grid_y")

		if isinstance(x, bool) or isinstance(y, bool) or not isinstance(x, int) or not isinstance(y, int):
			continue

		points.append((x, y))

	return points


def _decision(action: str, reason: str, **extra: object) -> dict:
	content: dict = {"action": action, "reason": reason}

	for name, value in extra.items():
		if value is None:
			continue

		# Решение сохраняется в JSONB: идентификаторы пишем строками.
		content[name] = str(value) if isinstance(value, UUID) else value

	return content


def _step_for_profile(behaviour: GameNpcBehaviour, perception: _Perception) -> tuple[str, dict]:
	"""Решение автоматики по профилю; запасное поведение — idle или ожидание."""
	senses = _senses(perception)
	sighted = {
		token.id for token, sense in zip(perception.tokens, senses, strict=True)
		if sense == "sight"
	}
	heard = {
		token.id for token, sense in zip(perception.tokens, senses, strict=True)
		if sense == "hearing"
	}
	target = behaviour.target_token_id
	target_seen = target is not None and target in sighted
	target_heard = target is not None and target in heard

	if target is not None and not target_seen:
		if target_heard:
			# Слышно, но не видно: идём на шум, не зная состояния цели.
			return "target_lost", _decision(
				"search_last_known", "target_heard", target_token_id=target,
			)

		# Цель потеряна: память сохраняется, движение — к последней известной точке.
		if behaviour.last_known_json is not None:
			return "target_lost", _decision(
				"search_last_known", "target_not_perceived",
				last_known=behaviour.last_known_json, target_token_id=target,
			)

		return "target_lost", _decision("wait_master", "target_not_perceived", target_token_id=target)

	if behaviour.profile == "follow":
		if not target_seen:
			# Запасное поведение вместо следования без цели.
			return "active", _decision("idle", "fallback_no_target")

		return "active", _decision("follow", "target_perceived", target_token_id=target)

	if behaviour.profile == "guard":
		if perception.tokens:
			first, sense = perception.tokens[0], senses[0]

			return "active", _decision(
				"alert", "intruder_heard" if sense == "hearing" else "intruder_perceived",
				target_token_id=first.id, sense=sense,
			)

		return "active", _decision("hold_position", "no_intruders")

	if behaviour.profile == "patrol":
		route = _route_points(behaviour)
		npc_token = perception.npc_token
		current = (npc_token.grid_x, npc_token.grid_y) if npc_token is not None else None

		if not route:
			# Пустой маршрут — запасное поведение вместо ожидания мастера.
			return "active", _decision("idle", "fallback_no_route")

		if perception.tokens:
			first, sense = perception.tokens[0], senses[0]

			return "active", _decision(
				"alert", "intruder_heard" if sense == "hearing" else "intruder_perceived",
				target_token_id=first.id, sense=sense,
			)

		for point in route:
			if point != current:
				return "active", _decision("patrol_next", "route_active", grid_x=point[0], grid_y=point[1])

		return "active", _decision("hold_position", "route_complete")

	return "active", _decision("idle", "idle_profile")


async def get_behaviour(session: AsyncSession, game_id: UUID, npc_id: UUID, actor_id: UUID) -> GameNpcBehaviour:
	"""Настройки поведения НПС; настройку видит только мастер игры."""
	await _require_master(session, game_id, actor_id)
	behaviour = await _get_behaviour(session, game_id, npc_id)

	if behaviour is None:
		raise errors.GameNotFound("Поведение НПС не настроено")

	return behaviour


async def list_behaviours(session: AsyncSession, game_id: UUID, actor_id: UUID) -> list[GameNpcBehaviour]:
	await _require_master(session, game_id, actor_id)
	result = await session.execute(
		select(GameNpcBehaviour)
		.where(GameNpcBehaviour.game_id == game_id)
		.options(lazyload("*"))
		.order_by(GameNpcBehaviour.npc_id)
	)
	return list(result.scalars().all())


async def create_behaviour(session: AsyncSession, game_id: UUID, npc_id: UUID, actor_id: UUID,
	data: NpcBehaviourCreate) -> GameNpcBehaviour:
	await _require_master(session, game_id, actor_id, lock=True)
	await _require_npc(session, npc_id)
	existing = await _get_behaviour(session, game_id, npc_id, lock=True)

	if existing is not None:
		raise errors.GameStateConflict("Для этого НПС поведение уже настроено")

	if data.scene_id is not None:
		if await _scene_of(session, data.scene_id, game_id) is None:
			raise errors.InvalidGameInput("Сцена не найдена в этой игре")

		if _npc_token(await _scene_tokens(session, data.scene_id), npc_id) is None:
			raise errors.InvalidGameInput("НПС не размещён в этой сцене")

		scene_id = data.scene_id
	else:
		# Без указания сцены берём ту, где НПС реально стоит; иначе он ждёт мастера.
		scene_id = await _find_scene_with_npc(session, game_id, npc_id)

	behaviour = GameNpcBehaviour(
		game_id=game_id,
		npc_id=npc_id,
		scene_id=scene_id,
		mode=data.mode,
		profile=data.profile,
		perception_radius=data.perception_radius,
		hearing_radius=data.hearing_radius,
		route_json=[point.model_dump() for point in data.route],
		target_token_id=data.target_token_id,
		status="waiting_master" if data.mode == "manual" else "active",
	)
	session.add(behaviour)
	await session.flush()
	await session.refresh(behaviour)
	return behaviour


async def update_behaviour(session: AsyncSession, game_id: UUID, npc_id: UUID, actor_id: UUID,
	data: NpcBehaviourUpdate) -> GameNpcBehaviour:
	"""Изменить настройки без сброса: непереданные поля остаются прежними."""
	await _require_master(session, game_id, actor_id, lock=True)
	behaviour = await _get_behaviour(session, game_id, npc_id, lock=True)

	if behaviour is None:
		raise errors.GameNotFound("Поведение НПС не настроено")

	changes = data.model_dump(exclude_unset=True, exclude={"clear_target"})
	scene_changed = False

	if "scene_id" in changes:
		scene_id = changes.pop("scene_id")

		if scene_id is None:
			raise errors.InvalidGameInput("Сцену можно заменить, но не снять")

		if await _scene_of(session, scene_id, game_id) is None:
			raise errors.InvalidGameInput("Сцена не найдена в этой игре")

		if _npc_token(await _scene_tokens(session, scene_id), npc_id) is None:
			raise errors.InvalidGameInput("НПС не размещён в этой сцене")

		scene_changed = scene_id != behaviour.scene_id
		behaviour.scene_id = scene_id

	if scene_changed and behaviour.target_token_id is not None:
		# Цель принадлежит старой сцене: в новой её нет, поэтому цель снимается.
		# Память о последней известной позиции при этом сохраняется.
		behaviour.target_token_id = None
		changes.pop("target_token_id", None)
		clear_target = False
	else:
		clear_target = data.clear_target

	if "target_token_id" in changes or clear_target:
		target = None if clear_target else changes.pop("target_token_id", None)

		if target is not None:
			found = (
				await session.execute(
					select(SceneToken.id).where(
						SceneToken.id == target, SceneToken.scene_id == behaviour.scene_id,
					)
				)
			).scalar_one_or_none()

			if found is None:
				raise errors.InvalidGameInput("Цель не найдена в сцене НПС")

		behaviour.target_token_id = target

	if "route" in changes:
		behaviour.route_json = list(changes.pop("route") or [])

	for field, value in changes.items():
		setattr(behaviour, field, value)

	await session.flush()
	await session.refresh(behaviour)
	return behaviour


async def delete_behaviour(session: AsyncSession, game_id: UUID, npc_id: UUID, actor_id: UUID) -> None:
	await _require_master(session, game_id, actor_id, lock=True)
	behaviour = await _get_behaviour(session, game_id, npc_id, lock=True)

	if behaviour is None:
		raise errors.GameNotFound("Поведение НПС не настроено")

	await session.delete(behaviour)
	await session.flush()


async def read_perception(session: AsyncSession, game_id: UUID, npc_id: UUID, actor_id: UUID) -> NpcPerceptionRead:
	"""Что НПС видит сейчас: только его собственный обзор."""
	behaviour = await get_behaviour(session, game_id, npc_id, actor_id)
	perception = await _perceive(session, behaviour)
	return _perception_view(perception)


async def step_behaviour(session: AsyncSession, game_id: UUID, npc_id: UUID, actor_id: UUID) -> dict:
	"""Шаг автоматики: решение, состояние и снимок собственного восприятия.

	Вручную ведомый НПС и НПС без размещения ждут мастера. Автоматика не
	двигает фишки: перемещение применяет мастер по решению. В ответ входят
	сообщения мастера (заметки), которые НПС получает на шаге.
	"""
	await _require_master(session, game_id, actor_id, lock=True)
	behaviour = await _get_behaviour(session, game_id, npc_id, lock=True)

	if behaviour is None:
		raise errors.GameNotFound("Поведение НПС не настроено")

	perception = await _perceive(session, behaviour)

	if behaviour.mode != "automatic":
		status = "waiting_master"
		decision = _decision("wait_master", "manual_mode", profile=behaviour.profile)
	elif not perception.available:
		# Без сцены, сетки или размещённого токена НПС не может действовать сам.
		status = "waiting_master"
		decision = _decision("wait_master", perception.reason or "no_perception")
	else:
		status, decision = _step_for_profile(behaviour, perception)

	behaviour.status = status
	behaviour.last_decision_json = decision
	behaviour.last_known_json = _remember_target(behaviour, perception, decision)
	messages = await _master_note_texts(session, game_id, npc_id)
	await session.flush()
	await session.refresh(behaviour)
	return {
		"status": behaviour.status,
		"decision": decision,
		"perception": _perception_view(perception).model_dump(),
		"messages": messages,
	}


def _remember_target(behaviour: GameNpcBehaviour, perception: _Perception, decision: dict) -> dict | None:
	"""Память НПС: последняя известная позиция цели, только своё восприятие.

	Запоминается только увиденное: услышанный шум даёт приблизительную
	дальность и не заменяет точную память о позиции.
	"""
	if decision.get("action") != "follow" or behaviour.target_token_id is None:
		return behaviour.last_known_json

	for token, distance, sense in zip(
		perception.tokens, perception.distances, _senses(perception), strict=True,
	):
		if token.id != behaviour.target_token_id or sense != "sight":
			continue

		return {
			"token_id": str(token.id),
			"grid_x": token.grid_x,
			"grid_y": token.grid_y,
			"distance": distance,
			"source": "sight",
			"observed_at": datetime.now(timezone.utc).isoformat(),
		}

	return behaviour.last_known_json


async def _master_note_texts(session: AsyncSession, game_id: UUID, npc_id: UUID) -> list[str]:
	"""Текстовые сообщения мастера (заметки), которые НПС получает на шаге.

	Заметка не расширяет восприятие и не меняет решение: она входит в контекст
	шага, чтобы НПС действовал «в рамках сообщений от мастера» (ТЗ §6.4).
	Возвращаются самые свежие заметки, не больше предела шага.
	"""
	result = await session.execute(
		select(GameNpcKnowledge.payload_json)
		.where(
			GameNpcKnowledge.game_id == game_id,
			GameNpcKnowledge.npc_id == npc_id,
			GameNpcKnowledge.kind == "note",
		)
		.order_by(GameNpcKnowledge.created_at.desc(), GameNpcKnowledge.id)
		.limit(MAX_STEP_MESSAGES)
	)

	texts: list[str] = []

	for payload in result.scalars().all():
		text = payload.get("text") if isinstance(payload, dict) else None

		if isinstance(text, str) and text:
			texts.append(text)

	return texts


async def add_knowledge(session: AsyncSession, game_id: UUID, npc_id: UUID, actor_id: UUID,
	data: NpcKnowledgeCreate) -> GameNpcKnowledge:
	"""Мастер передаёт НПС знание: раскрытую позицию цели или заметку.

	Знание не расширяет восприятие: оно кладётся в память как последняя
	известная позиция с явным источником, а текстовые заметки остаются
	отдельным списком для разбора решений.
	"""
	await _require_master(session, game_id, actor_id, lock=True)
	behaviour = await _get_behaviour(session, game_id, npc_id, lock=True)

	if behaviour is None:
		raise errors.GameNotFound("Поведение НПС не настроено")

	count = (
		await session.execute(
			select(func.count())
			.select_from(GameNpcKnowledge)
			.where(GameNpcKnowledge.game_id == game_id, GameNpcKnowledge.npc_id == npc_id)
		)
	).scalar_one()

	if count >= MAX_KNOWLEDGE_PER_NPC:
		raise errors.GameStateConflict("Достигнут предел знаний НПС")

	payload: dict = {}

	if data.kind == "target_position":
		token = (
			await session.execute(
				select(SceneToken).where(
					SceneToken.id == data.target_token_id,
					SceneToken.scene_id == behaviour.scene_id,
				)
			)
		).scalar_one_or_none()

		if token is None:
			raise errors.InvalidGameInput("Цель не найдена в сцене НПС")

		payload = {
			"token_id": str(token.id),
			"grid_x": token.grid_x,
			"grid_y": token.grid_y,
			"scene_id": str(behaviour.scene_id),
		}
		# Раскрытая позиция становится памятью, но не заменяет цель автоматики.
		behaviour.last_known_json = {
			**payload,
			"source": "master",
			"observed_at": datetime.now(timezone.utc).isoformat(),
		}
	else:
		payload = {"text": data.text}

	knowledge = GameNpcKnowledge(
		game_id=game_id,
		npc_id=npc_id,
		source="master",
		kind=data.kind,
		payload_json=payload,
		created_by=actor_id,
	)
	session.add(knowledge)
	await session.flush()
	await session.refresh(knowledge)
	return knowledge


async def list_knowledge(session: AsyncSession, game_id: UUID, npc_id: UUID, actor_id: UUID) -> list[GameNpcKnowledge]:
	"""Список знаний НПС; читает только мастер игры."""
	await _require_master(session, game_id, actor_id)
	result = await session.execute(
		select(GameNpcKnowledge)
		.where(GameNpcKnowledge.game_id == game_id, GameNpcKnowledge.npc_id == npc_id)
		.options(lazyload("*"))
		.order_by(GameNpcKnowledge.created_at.desc(), GameNpcKnowledge.id)
	)
	return list(result.scalars().all())


async def step_automatic(session: AsyncSession, game_id: UUID, actor_id: UUID) -> list[dict]:
	"""Шаг всех автоматических НПС игры: событие раунда двигает их решения.

	Автоматика по-прежнему не перемещает фишки: она фиксирует решение и
	память, а перемещение применяет мастер. Ручные НПС не трогаются. В каждый
	шаг входят сообщения мастера (заметки), полученные этим НПС.
	"""
	await _require_master(session, game_id, actor_id, lock=True)
	result = await session.execute(
		select(GameNpcBehaviour)
		.where(GameNpcBehaviour.game_id == game_id, GameNpcBehaviour.mode == "automatic")
		.options(lazyload("*"))
		.order_by(GameNpcBehaviour.npc_id)
	)
	steps: list[dict] = []

	for behaviour in result.scalars().all():
		perception = await _perceive(session, behaviour)

		if not perception.available:
			status = "waiting_master"
			decision = _decision("wait_master", perception.reason or "no_perception")
		else:
			status, decision = _step_for_profile(behaviour, perception)

		behaviour.status = status
		behaviour.last_decision_json = decision
		behaviour.last_known_json = _remember_target(behaviour, perception, decision)
		messages = await _master_note_texts(session, game_id, behaviour.npc_id)
		steps.append({
			"npc_id": str(behaviour.npc_id),
			"status": status,
			"decision": decision,
			"messages": messages,
		})

	await session.flush()
	return steps


async def step_automatic_for_session(session: AsyncSession, session_id: UUID, actor_id: UUID) -> list[dict]:
	"""Шаг автоматических НПС игры, к которой относится сессия (событие раунда)."""
	game_id = (
		await session.execute(select(GameSession.game_id).where(GameSession.id == session_id))
	).scalar_one_or_none()

	if game_id is None:
		raise errors.GameNotFound("Сессия не найдена")

	return await step_automatic(session, game_id, actor_id)


async def delete_knowledge(session: AsyncSession, game_id: UUID, npc_id: UUID,
	knowledge_id: UUID, actor_id: UUID) -> None:
	"""Удалить знание может только мастер игры."""
	await _require_master(session, game_id, actor_id, lock=True)
	knowledge = (
		await session.execute(
			select(GameNpcKnowledge)
			.where(
				GameNpcKnowledge.id == knowledge_id,
				GameNpcKnowledge.game_id == game_id,
				GameNpcKnowledge.npc_id == npc_id,
			)
			.options(lazyload("*"))
			.with_for_update()
		)
	).scalar_one_or_none()

	if knowledge is None:
		raise errors.GameNotFound("Знание НПС не найдено")

	await session.delete(knowledge)
	await session.flush()
