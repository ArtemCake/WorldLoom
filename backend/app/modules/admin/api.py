# backend/app/modules/admin/api.py

"""Административный API правил систем и переиспользуемых основ.

Другие административные разделы переносятся отдельно.
Транзакциями управляет HTTP-адаптер, а не предметные сервисы.
"""

from __future__ import annotations
import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Annotated
from uuid import UUID
from fastapi import APIRouter, Depends, HTTPException, Query, Response
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession
from backend.app.infrastructure.database.session import get_async_session
from backend.app.modules.admin.dependencies import require_content_manager
from backend.app.modules.game_systems.errors import GameSystemError, GameSystemDeletionBlocked, GameSystemNotFound, GameSystemRulesConflict, GameSystemRulesStorageError, InvalidGameSystemRules
from backend.app.modules.game_systems.schemas.game_rules import (GameSystemRulesDraftCreate, GameSystemRulesDraftRead, GameSystemRulesDraftState, GameSystemRulesDraftUpdate,
	GameSystemRulesPublish, GameSystemRulesPublishedState, GameSystemRulesVersionRead)
from backend.app.modules.game_systems.schemas.game_system_origin import (GameSystemDraftEngineSet, GameSystemEngineEditorUpdate,
    GameSystemEngineOriginRead, GameSystemFromEngineCreate)
from backend.app.modules.game_systems.schemas.game_system_versions import (GameSystemMechanicDraftCreate, GameSystemMechanicDraftRead,
    GameSystemMechanicDraftState, GameSystemMechanicDraftUpdate, GameSystemMechanicPublish, GameSystemMechanicPublishedState,
    GameSystemMechanicVersionPage, GameSystemMechanicVersionRead, GameSystemTextDraftCreate, GameSystemTextDraftRead,
    GameSystemTextDraftState, GameSystemTextDraftUpdate, GameSystemTextPublish, GameSystemTextPublishedState,
    GameSystemTextVersionPage, GameSystemTextVersionRead, GameSystemCurrentVersionState, GameSystemVersionBind,
    GameSystemVersionPage, GameSystemVersionPublish, GameSystemVersionRead, GameSystemPublishedDocumentState)
from backend.app.modules.game_systems.schemas.rules.rule_engine_lifecycle import RuleEngineRemovalPreview
from backend.app.modules.game_systems.schemas.rules.rule_engine_removal import RuleEngineRemovalPlan
from backend.app.modules.game_systems.schemas.rules.rule_engines import (RuleEngineActivityUpdate, RuleEngineCreate, RuleEngineDelete, RuleEngineDeleteRead, RuleEngineDraftRead,
                                                                         RuleEngineDraftUpdate, RuleEngineEditorRead, RuleEnginePage, RuleEnginePublish, RuleEngineRead, RuleEngineVersionPage, RuleEngineVersionRead)
from backend.app.modules.game_systems.services import editor_service
from backend.app.modules.game_systems.services import element_lock_service
from backend.app.modules.game_systems.schemas.element_lock import GameSystemElementLockAcquire, GameSystemElementLockRead
from backend.app.modules.game_systems.services import mechanic_service
from backend.app.modules.game_systems.services import text_service
from backend.app.modules.game_systems.services import version_service
from backend.app.modules.game_systems.services import rule_engine_lifecycle_service as lifecycle
from backend.app.modules.game_systems.services import rule_engine_removal_service as removal
from backend.app.modules.game_systems.services import rule_engine_service as engines
from backend.app.modules.users.models.user import User
from backend.app.web.csrf import enforce_csrf
from backend.app.modules.game_systems.schemas.game_system_editor import GameSystemEditorCreate, GameSystemEditorRead, GameSystemEditorUpdate
from backend.app.modules.game_systems.services.delete_service import delete_game_system
from backend.app.modules.game_systems.schemas.game_rules import GameSystemRulesVersionPage
from backend.app.modules.rules.schemas.workspace_overview import WorkspaceOverview
from backend.app.modules.rules.services import workspace_overview
from backend.app.modules.rules.schemas.books.book_migration import RuleBookMigrationRead
from backend.app.modules.rules.schemas.books.migrate_rulebook_request import MigrateRulebookRequest
from backend.app.modules.rules.services.books.rulebook_service import migrate_system_rulebook
from backend.app.modules.rules import errors as rules_errors


logger = logging.getLogger(__name__)

SessionDependency = Annotated[AsyncSession, Depends(get_async_session)]
ContentManagerDependency = Annotated[User, Depends(require_content_manager)]

def _content_actor_id(actor: ContentManagerDependency) -> UUID:
	"""Получить идентификатор только из проверенного пользователя."""
	actor_id = getattr(actor, "id", None)

	if not isinstance(actor_id, UUID):
		raise HTTPException(
			status_code=401,
			detail="Требуется авторизованный пользователь",
			headers={"Cache-Control": "no-store"},
		)

	return actor_id

ActorDependency = Annotated[UUID, Depends(_content_actor_id)]

router = APIRouter(
	prefix="/admin",
	tags=["admin"],
	dependencies=[Depends(require_content_manager)],
	responses={
		401: {"description": "Авторизация не подтверждена"},
		403: {"description": "Недостаточно прав"},
		404: {"description": "Система, основа или публикация не найдена"},
		409: {"description": "Конфликт состояния или ограничений данных"},
		422: {"description": "Некорректные входные данные"},
		500: {"description": "Внутренняя ошибка"},
	},
)

def _http_error(status_code: int, detail: str) -> HTTPException:
	return HTTPException(status_code=status_code, detail=detail, headers={"Cache-Control": "no-store"})

def _rules_http_error(error: GameSystemError) -> HTTPException:
	"""Не возвращать клиенту текст внутренних исключений."""
	if isinstance(error, GameSystemNotFound):
		return _http_error(404, "Игровая система, основа или публикация не найдена")

	if isinstance(error, GameSystemDeletionBlocked):
		return _http_error(
			409,
			"Удаление блокируют связанные данные: "
			+ ", ".join(error.blockers)
			+ ". Сначала удалите их или деактивируйте систему",
			)
	if isinstance(error, GameSystemRulesConflict):
		return _http_error(
			409,
			"Операция несовместима с текущим состоянием данных. "
			"Получите актуальное состояние и проверьте ревизию, "
			"происхождение правил, активность и наличие публикаций",
		)

	if isinstance(error, InvalidGameSystemRules):
		return _http_error(422, "Входные данные или профиль правил не прошли проверку")

	if isinstance(error, GameSystemRulesStorageError):
		return _http_error(500, "Не удалось прочитать сохранённые правила")

	return _http_error(500, "Не удалось выполнить операцию с правилами")

def _book_http_error(error: rules_errors.RuleBookError | rules_errors.RuleArticleError) -> HTTPException:
	"""Преобразовать ошибку модуля правил в безопасный HTTP-ответ."""
	if isinstance(error, (rules_errors.RuleBookNotFound, rules_errors.RuleArticleNotFound)):
		return _http_error(404, "Игровая система, книга или публикация не найдена")

	if isinstance(error, (rules_errors.RuleBookConflict, rules_errors.RuleArticleConflict)):
		return _http_error(
			409,
			"Перенос конфликтует с текущим состоянием книги или системы. "
			"Проверьте актуальную ревизию и занятый код книги",
		)

	if isinstance(error, (rules_errors.InvalidRuleBook, rules_errors.InvalidRuleArticle)):
		return _http_error(422, "Раздел rulebook или входные данные не прошли проверку")

	if isinstance(error, (rules_errors.RuleBookStorageError, rules_errors.RuleArticleStorageError)):
		return _http_error(500, "Не удалось прочитать сохранённые данные книги")

	return _http_error(500, "Не удалось выполнить операцию с правилами")

def _integrity_http_error(error: IntegrityError) -> HTTPException:
	"""Преобразовать известные нарушения PostgreSQL без разбора текста SQL."""
	original = error.orig
	cause = getattr(original, "__cause__", None)
	sqlstate = (
			getattr(original, "sqlstate", None)
			or getattr(original, "pgcode", None)
			or getattr(cause, "sqlstate", None)
			or getattr(cause, "pgcode", None)
	)

	if sqlstate == "23505":
		return _http_error(
			409,
			"Операция нарушает уникальность данных. "
			"Проверьте идентификатор основы и актуальное состояние публикаций",
		)

	if sqlstate == "23503":
		return _http_error(
			409,
			"Операция конфликтует со связанными данными. "
			"Обновите состояние; удаление используемых данных может быть запрещено",
		)

	return _http_error(500, "Не удалось сохранить данные правил")

@asynccontextmanager
async def _rules_operation(session: AsyncSession, *, write: bool) -> AsyncIterator[None]:
	"""Завершить транзакцию до успешного возврата результата."""
	try:
		yield

		if write:
			await session.commit()
		else:
			await session.rollback()

	except GameSystemError as exc:
		await session.rollback()
		error = _rules_http_error(exc)

		if error.status_code >= 500:
			logger.exception("Ошибка административной операции правил")

		raise error from exc

	except (rules_errors.RuleBookError, rules_errors.RuleArticleError) as exc:
		await session.rollback()
		error = _book_http_error(exc)

		if error.status_code >= 500:
			logger.exception("Ошибка административной операции книг")

		raise error from exc

	except IntegrityError as exc:
		await session.rollback()
		error = _integrity_http_error(exc)

		if error.status_code >= 500:
			logger.exception("Неизвестное нарушение ограничений при операции правил")

		raise error from exc

	except BaseException:
		await session.rollback()
		raise

@router.get("/game-systems/{system_id}/rules/draft", response_model=GameSystemRulesDraftState, operation_id="adminGetGameSystemRulesDraft")
async def get_rules_draft(system_id: UUID, response: Response, session: SessionDependency) -> GameSystemRulesDraftState:
	response.headers["Cache-Control"] = "no-store"

	async with _rules_operation(session, write=False):
		return await editor_service.get_rules_draft(session, system_id)

@router.post("/game-systems/{system_id}/rules/draft", response_model=GameSystemRulesDraftRead, status_code=201, operation_id="adminCreateGameSystemRulesDraft",
	dependencies=[Depends(enforce_csrf)])
async def create_rules_draft(system_id: UUID, data: GameSystemRulesDraftCreate, response: Response, session: SessionDependency) -> GameSystemRulesDraftRead:
	response.headers["Cache-Control"] = "no-store"

	async with _rules_operation(session, write=True):
		return await editor_service.create_rules_draft(session, system_id, data)

@router.patch("/game-systems/{system_id}/rules/draft", response_model=GameSystemRulesDraftRead, operation_id="adminUpdateGameSystemRulesDraft",
	dependencies=[Depends(enforce_csrf)])
async def update_rules_draft(system_id: UUID, data: GameSystemRulesDraftUpdate, response: Response, session: SessionDependency) -> GameSystemRulesDraftRead:
	response.headers["Cache-Control"] = "no-store"

	async with _rules_operation(session, write=True):
		return await editor_service.update_rules_draft(session, system_id, data)

@router.put("/game-systems/{system_id}/rules/engine", response_model=GameSystemRulesDraftRead, operation_id="adminSetGameSystemRulesEngine",
            dependencies=[Depends(enforce_csrf)])
async def set_rules_engine(system_id: UUID, data: GameSystemDraftEngineSet, response: Response, session: SessionDependency, actor: ContentManagerDependency) -> GameSystemRulesDraftRead:
	response.headers["Cache-Control"] = "no-store"
	actor_id = _content_actor_id(actor)

	async with _rules_operation(session, write=True):
		return await editor_service.set_rules_draft_engine(session, system_id, actor_id, data)

@router.post("/game-systems/{system_id}/rules/publish", response_model=GameSystemRulesVersionRead, status_code=201, operation_id="adminPublishGameSystemRules",
	dependencies=[Depends(enforce_csrf)])
async def publish_rules(system_id: UUID, data: GameSystemRulesPublish, response: Response, session: SessionDependency) -> GameSystemRulesVersionRead:
	response.headers["Cache-Control"] = "no-store"

	async with _rules_operation(session, write=True):
		return await editor_service.publish_rules_version(session, system_id, data)

@router.get("/game-systems/{system_id}/rules/latest", response_model=GameSystemRulesPublishedState, operation_id="adminGetGameSystemPublishedRules")
async def get_latest_rules(system_id: UUID, response: Response, session: SessionDependency) -> GameSystemRulesPublishedState:
	response.headers["Cache-Control"] = "no-store"

	async with _rules_operation(session, write=False):
		version = await editor_service.get_latest_rules_version(session, system_id, active_only=False)
		return GameSystemRulesPublishedState(version=version)

@router.get("/game-systems/{system_id}/rules/versions", response_model=GameSystemRulesVersionPage)
async def get_rules_history(system_id: UUID, response: Response, session: SessionDependency, limit: int = 20, before: int | None = None):
	response.headers["Cache-Control"] = "no-store"

	async with _rules_operation(session, write=False):
		return await editor_service.list_publications(session, system_id, active_only=False, limit=limit, before=before)

@router.get("/game-systems/{system_id}/rules/versions/{version_id}", response_model=GameSystemRulesVersionRead)
async def get_system_rules_version(system_id: UUID, version_id: UUID, response: Response, session: SessionDependency):
	response.headers["Cache-Control"] = "no-store"

	async with _rules_operation(session, write=False):
		return await editor_service.get_rules_version(session, system_id, version_id, active_only=False)


@router.get("/rule-engines", response_model=RuleEnginePage, operation_id="adminListRuleEngines")
async def list_engines(response: Response, session: SessionDependency, actor_id: ActorDependency, owned_only: bool = False, limit: int = Query(default=50, ge=1, le=100),
		offset: int = Query(default=0, ge=0)) -> RuleEnginePage:
	response.headers["Cache-Control"] = "no-store"

	async with _rules_operation(session, write=False):
		return await engines.list_rule_engines(session, actor_id, owned_only=owned_only, limit=limit, offset=offset)

@router.post("/rule-engines", response_model=RuleEngineEditorRead, status_code=201, operation_id="adminCreateRuleEngine", dependencies=[Depends(enforce_csrf)])
async def create_engine(data: RuleEngineCreate, response: Response, session: SessionDependency, actor_id: ActorDependency) -> RuleEngineEditorRead:
	response.headers["Cache-Control"] = "no-store"

	async with _rules_operation(session, write=True):
		return await engines.create_engine_with_draft(session, actor_id, data)

@router.get("/rule-engines/{engine_id}/draft", response_model=RuleEngineDraftRead, operation_id="adminGetRuleEngineDraft")
async def get_engine_draft(engine_id: UUID, response: Response, session: SessionDependency, actor_id: ActorDependency) -> RuleEngineDraftRead:
	response.headers["Cache-Control"] = "no-store"

	async with _rules_operation(session, write=False):
		return await engines.get_engine_draft(session, engine_id, actor_id)

@router.put("/rule-engines/{engine_id}/draft", response_model=RuleEngineDraftRead, operation_id="adminSaveRuleEngineDraft", dependencies=[Depends(enforce_csrf)])
async def save_engine_draft(engine_id: UUID, data: RuleEngineDraftUpdate, response: Response, session: SessionDependency, actor_id: ActorDependency) -> RuleEngineDraftRead:
	response.headers["Cache-Control"] = "no-store"

	async with _rules_operation(session, write=True):
		return await engines.update_engine_draft(session, engine_id, actor_id, data)

@router.post("/rule-engines/{engine_id}/publish", response_model=RuleEngineVersionRead, status_code=201, operation_id="adminPublishRuleEngine",
	dependencies=[Depends(enforce_csrf)])
async def publish_engine(engine_id: UUID, data: RuleEnginePublish, response: Response, session: SessionDependency, actor_id: ActorDependency) -> RuleEngineVersionRead:
	response.headers["Cache-Control"] = "no-store"

	async with _rules_operation(session, write=True):
		return await engines.publish_engine_version(session, engine_id, actor_id, data)

@router.get("/rule-engines/{engine_id}/versions", response_model=RuleEngineVersionPage, operation_id="adminListRuleEngineVersions")
async def list_versions(engine_id: UUID, response: Response, session: SessionDependency, actor_id: ActorDependency, limit: int = Query(default=50, ge=1, le=100),
		offset: int = Query(default=0, ge=0)) -> RuleEngineVersionPage:
	response.headers["Cache-Control"] = "no-store"

	async with _rules_operation(session, write=False):
		return await engines.list_engine_versions(session, engine_id, actor_id, limit=limit, offset=offset)

@router.get("/rule-engines/{engine_id}/versions/{version_id}", response_model=RuleEngineVersionRead, operation_id="adminGetRuleEngineVersion")
async def get_version(engine_id: UUID, version_id: UUID, response: Response, session: SessionDependency, actor_id: ActorDependency) -> RuleEngineVersionRead:
	response.headers["Cache-Control"] = "no-store"

	async with _rules_operation(session, write=False):
		return await engines.get_engine_version(session, engine_id, version_id, actor_id)

@router.patch("/rule-engines/{engine_id}/activity", response_model=RuleEngineRead, operation_id="adminSetRuleEngineActivity", dependencies=[Depends(enforce_csrf)])
async def set_engine_activity(engine_id: UUID, data: RuleEngineActivityUpdate, response: Response, session: SessionDependency, actor_id: ActorDependency) -> RuleEngineRead:
	response.headers["Cache-Control"] = "no-store"

	async with _rules_operation(session, write=True):
		return await engines.set_engine_activity(session, engine_id, actor_id, data)

@router.delete("/rule-engines/{engine_id}", response_model=RuleEngineDeleteRead, operation_id="adminDeleteUnpublishedRuleEngine", dependencies=[Depends(enforce_csrf)])
async def delete_engine(engine_id: UUID, data: RuleEngineDelete, response: Response, session: SessionDependency, actor_id: ActorDependency) -> RuleEngineDeleteRead:
	response.headers["Cache-Control"] = "no-store"

	async with _rules_operation(session, write=True):
		return await engines.delete_unpublished_engine(session, engine_id, actor_id, data)

@router.get("/rule-engines/{engine_id}/removal-preview", response_model=RuleEngineRemovalPreview, operation_id="adminPreviewRuleEngineRemoval")
async def preview_engine_removal(engine_id: UUID, response: Response, session: SessionDependency, actor_id: ActorDependency) -> RuleEngineRemovalPreview:
	response.headers["Cache-Control"] = "no-store"

	async with _rules_operation(session, write=False):
		return await lifecycle.preview_engine_removal(session, engine_id, actor_id)

@router.get("/rule-engines/{engine_id}/removal-plan", response_model=RuleEngineRemovalPlan, operation_id="adminGetRuleEngineRemovalPlan")
async def get_engine_removal_plan(engine_id: UUID, response: Response, session: SessionDependency, actor_id: ActorDependency) -> RuleEngineRemovalPlan:
	response.headers["Cache-Control"] = "no-store"

	async with _rules_operation(session, write=False):
		return await removal.get_removal_plan(session, engine_id, actor_id)

@router.post("/game-systems/editor/create", response_model=GameSystemEditorRead, status_code=201,
             operation_id="adminCreateGameSystemWithDraft", dependencies=[Depends(enforce_csrf)])
async def create_system_with_draft(data: GameSystemEditorCreate, response: Response, session: SessionDependency, actor_id: ActorDependency) -> GameSystemEditorRead:
	response.headers["Cache-Control"] = "no-store"

	async with _rules_operation(session, write=True):
		return await editor_service.create_system_with_draft(session, data, owner_id=actor_id)

@router.put("/game-systems/{system_id}/editor", response_model=GameSystemEditorRead, operation_id="adminSaveGameSystemWithDraft",
            dependencies=[Depends(enforce_csrf)])
async def save_system_with_draft(system_id: UUID, data: GameSystemEditorUpdate, response: Response, session: SessionDependency) -> GameSystemEditorRead:
	response.headers["Cache-Control"] = "no-store"

	async with _rules_operation(session, write=True):
		return await editor_service.update_system_with_draft(session, system_id, data)

@router.post("/game-systems/from-engine", response_model=GameSystemEditorRead, status_code=201,
             operation_id="adminCreateGameSystemFromEngine", dependencies=[Depends(enforce_csrf)])
async def create_system_from_engine(data: GameSystemFromEngineCreate, response: Response, session: SessionDependency,
                                    actor_id: ActorDependency) -> GameSystemEditorRead:
	response.headers["Cache-Control"] = "no-store"

	async with _rules_operation(session, write=True):
		return await editor_service.create_system_from_engine(session, actor_id, data)

@router.get("/game-systems/{system_id}/editor/engine", response_model=GameSystemEngineOriginRead, operation_id="adminGetGameSystemEngineOrigin")
async def get_system_engine_origin(system_id: UUID, response: Response, session: SessionDependency) -> GameSystemEngineOriginRead:
	response.headers["Cache-Control"] = "no-store"

	async with _rules_operation(session, write=False):
		return await editor_service.get_system_engine_origin(session, system_id)

@router.get("/game-systems/{system_id}/workspace", response_model=WorkspaceOverview, operation_id="adminGetGameSystemWorkspace")
async def get_system_workspace(system_id: UUID, response: Response, session: SessionDependency) -> WorkspaceOverview:
	response.headers["Cache-Control"] = "no-store"

	async with _rules_operation(session, write=False):
		return await workspace_overview.get_workspace_overview(session, system_id)

@router.put("/game-systems/{system_id}/editor/engine", response_model=GameSystemEditorRead,
            operation_id="adminUpdateGameSystemFromEngine", dependencies=[Depends(enforce_csrf)])
async def save_system_from_engine(system_id: UUID, data: GameSystemEngineEditorUpdate, response: Response, session: SessionDependency,
                                  actor_id: ActorDependency) -> GameSystemEditorRead:
	response.headers["Cache-Control"] = "no-store"

	async with _rules_operation(session, write=True):
		return await editor_service.update_system_from_engine(session, system_id, actor_id, data)

@router.delete("/game-systems/{system_id}", operation_id="adminDeleteGameSystem", dependencies=[Depends(enforce_csrf)])
async def remove_game_system(system_id: UUID, response: Response, session: SessionDependency) -> dict:
	response.headers["Cache-Control"] = "no-store"

	async with _rules_operation(session, write=True):
		return await delete_game_system(session, system_id)

@router.post("/game-systems/{system_id}/rules/current/{version_id}", response_model=GameSystemRulesVersionRead, operation_id="adminSetCurrentGameSystemRulesVersion",
	dependencies=[Depends(enforce_csrf)])
async def set_current_rules_version(system_id: UUID, version_id: UUID, response: Response, session: SessionDependency) -> GameSystemRulesVersionRead:
	response.headers["Cache-Control"] = "no-store"

	async with _rules_operation(session, write=True):
		return await editor_service.set_current_rules_version(session, system_id, version_id)


@router.post("/game-systems/{system_id}/rules/migrate-rulebook", response_model=RuleBookMigrationRead, status_code=201,
	operation_id="adminMigrateGameSystemRulebook", dependencies=[Depends(enforce_csrf)])
async def migrate_system_rulebook_route(
	system_id: UUID,
	data: MigrateRulebookRequest,
	response: Response,
	session: SessionDependency,
	actor_id: ActorDependency,
) -> RuleBookMigrationRead:
	"""Перенести раздел rulebook карточки системы в отдельную книгу.

	Создаёт книгу, заполняет её текстами из ``rulebook`` в черновике
	системы; числовой профиль правил не изменяется.

	Требования:
	- в черновике должен быть раздел ``rulebook`` с текстами;
	- черновик системы блокируется на время операции;
	- вызывающий слой обязан проверить право управления системой
	  (зависимость ``require_content_manager``).
	"""
	response.headers["Cache-Control"] = "no-store"

	async with _rules_operation(session, write=True):
		system, draft = await editor_service.lock_rules_draft_for_migration(session, system_id)

		rules_json = draft["rules_json"]
		rulebook = rules_json.get("rulebook") if isinstance(rules_json, dict) else None

		if not isinstance(rulebook, dict) or not rulebook:
			raise HTTPException(
				status_code=422,
				detail="В черновике правил отсутствует раздел rulebook с текстами",
				headers={"Cache-Control": "no-store"},
			)

		title = data.title or system["name"]

		result = await migrate_system_rulebook(
			session,
			system_id=system_id,
			actor_id=actor_id,
			rules_json=rules_json,
			title=title,
			summary=data.summary,
			language=data.language,
			edition_key=data.edition_key,
		)

		return result


# --------------------------------------------------------------------------- #
# Раздельные текстовые правила системы.
# --------------------------------------------------------------------------- #

@router.get("/game-systems/{system_id}/text/draft", response_model=GameSystemTextDraftState, operation_id="adminGetGameSystemTextDraft")
async def get_text_draft(system_id: UUID, response: Response, session: SessionDependency) -> GameSystemTextDraftState:
	response.headers["Cache-Control"] = "no-store"

	async with _rules_operation(session, write=False):
		return await text_service.get_text_draft(session, system_id)


@router.post("/game-systems/{system_id}/text/draft", response_model=GameSystemTextDraftRead, status_code=201, operation_id="adminCreateGameSystemTextDraft",
	dependencies=[Depends(enforce_csrf)])
async def create_text_draft(system_id: UUID, data: GameSystemTextDraftCreate, response: Response, session: SessionDependency) -> GameSystemTextDraftRead:
	response.headers["Cache-Control"] = "no-store"

	async with _rules_operation(session, write=True):
		return await text_service.create_text_draft(session, system_id, data)


@router.patch("/game-systems/{system_id}/text/draft", response_model=GameSystemTextDraftRead, operation_id="adminUpdateGameSystemTextDraft",
	dependencies=[Depends(enforce_csrf)])
async def update_text_draft(system_id: UUID, data: GameSystemTextDraftUpdate, response: Response, session: SessionDependency,
	actor_id: ActorDependency) -> GameSystemTextDraftRead:
	response.headers["Cache-Control"] = "no-store"

	async with _rules_operation(session, write=True):
		return await text_service.update_text_draft(session, system_id, data, actor_id=actor_id)


@router.post("/game-systems/{system_id}/text/publish", response_model=GameSystemTextVersionRead, status_code=201, operation_id="adminPublishGameSystemText",
	dependencies=[Depends(enforce_csrf)])
async def publish_text(system_id: UUID, data: GameSystemTextPublish, response: Response, session: SessionDependency) -> GameSystemTextVersionRead:
	response.headers["Cache-Control"] = "no-store"

	async with _rules_operation(session, write=True):
		return await text_service.publish_text_version(session, system_id, data)


@router.get("/game-systems/{system_id}/text/latest", response_model=GameSystemTextPublishedState, operation_id="adminGetGameSystemLatestText")
async def get_latest_text(system_id: UUID, response: Response, session: SessionDependency) -> GameSystemTextPublishedState:
	response.headers["Cache-Control"] = "no-store"

	async with _rules_operation(session, write=False):
		version = await text_service.get_latest_text_version(session, system_id, active_only=False)
		return GameSystemTextPublishedState(version=version)


@router.get("/game-systems/{system_id}/text/versions", response_model=GameSystemTextVersionPage, operation_id="adminListGameSystemTextVersions")
async def list_text_versions(system_id: UUID, response: Response, session: SessionDependency, limit: int = 20, before: int | None = None):
	response.headers["Cache-Control"] = "no-store"

	async with _rules_operation(session, write=False):
		return await text_service.list_text_versions(session, system_id, active_only=False, limit=limit, before=before)


@router.get("/game-systems/{system_id}/text/versions/{version_id}", response_model=GameSystemTextVersionRead, operation_id="adminGetGameSystemTextVersion")
async def get_text_version(system_id: UUID, version_id: UUID, response: Response, session: SessionDependency) -> GameSystemTextVersionRead:
	response.headers["Cache-Control"] = "no-store"

	async with _rules_operation(session, write=False):
		return await text_service.get_text_version(session, system_id, version_id, active_only=False)


# --------------------------------------------------------------------------- #
# Раздельная механика системы.
# --------------------------------------------------------------------------- #

@router.get("/game-systems/{system_id}/mechanic/draft", response_model=GameSystemMechanicDraftState, operation_id="adminGetGameSystemMechanicDraft")
async def get_mechanic_draft(system_id: UUID, response: Response, session: SessionDependency) -> GameSystemMechanicDraftState:
	response.headers["Cache-Control"] = "no-store"

	async with _rules_operation(session, write=False):
		return await mechanic_service.get_mechanic_draft(session, system_id)


@router.post("/game-systems/{system_id}/mechanic/draft", response_model=GameSystemMechanicDraftRead, status_code=201, operation_id="adminCreateGameSystemMechanicDraft",
	dependencies=[Depends(enforce_csrf)])
async def create_mechanic_draft(system_id: UUID, data: GameSystemMechanicDraftCreate, response: Response, session: SessionDependency) -> GameSystemMechanicDraftRead:
	response.headers["Cache-Control"] = "no-store"

	async with _rules_operation(session, write=True):
		return await mechanic_service.create_mechanic_draft(session, system_id, data)


@router.patch("/game-systems/{system_id}/mechanic/draft", response_model=GameSystemMechanicDraftRead, operation_id="adminUpdateGameSystemMechanicDraft",
	dependencies=[Depends(enforce_csrf)])
async def update_mechanic_draft(system_id: UUID, data: GameSystemMechanicDraftUpdate, response: Response, session: SessionDependency,
	actor_id: ActorDependency) -> GameSystemMechanicDraftRead:
	response.headers["Cache-Control"] = "no-store"

	async with _rules_operation(session, write=True):
		return await mechanic_service.update_mechanic_draft(session, system_id, data, actor_id=actor_id)


@router.post("/game-systems/{system_id}/mechanic/publish", response_model=GameSystemMechanicVersionRead, status_code=201, operation_id="adminPublishGameSystemMechanic",
	dependencies=[Depends(enforce_csrf)])
async def publish_mechanic(system_id: UUID, data: GameSystemMechanicPublish, response: Response, session: SessionDependency) -> GameSystemMechanicVersionRead:
	response.headers["Cache-Control"] = "no-store"

	async with _rules_operation(session, write=True):
		return await mechanic_service.publish_mechanic_version(session, system_id, data)


@router.get("/game-systems/{system_id}/mechanic/latest", response_model=GameSystemMechanicPublishedState, operation_id="adminGetGameSystemLatestMechanic")
async def get_latest_mechanic(system_id: UUID, response: Response, session: SessionDependency) -> GameSystemMechanicPublishedState:
	response.headers["Cache-Control"] = "no-store"

	async with _rules_operation(session, write=False):
		version = await mechanic_service.get_latest_mechanic_version(session, system_id, active_only=False)
		return GameSystemMechanicPublishedState(version=version)


@router.get("/game-systems/{system_id}/mechanic/versions", response_model=GameSystemMechanicVersionPage, operation_id="adminListGameSystemMechanicVersions")
async def list_mechanic_versions(system_id: UUID, response: Response, session: SessionDependency, limit: int = 20, before: int | None = None):
	response.headers["Cache-Control"] = "no-store"

	async with _rules_operation(session, write=False):
		return await mechanic_service.list_mechanic_versions(session, system_id, active_only=False, limit=limit, before=before)


@router.get("/game-systems/{system_id}/mechanic/versions/{version_id}", response_model=GameSystemMechanicVersionRead, operation_id="adminGetGameSystemMechanicVersion")
async def get_mechanic_version(system_id: UUID, version_id: UUID, response: Response, session: SessionDependency) -> GameSystemMechanicVersionRead:
	response.headers["Cache-Control"] = "no-store"

	async with _rules_operation(session, write=False):
		return await mechanic_service.get_mechanic_version(session, system_id, version_id, active_only=False)


# --------------------------------------------------------------------------- #
# Сессионные блокировки элемента черновика (ПР-07, ОЭ-12).
# --------------------------------------------------------------------------- #

@router.get("/game-systems/{system_id}/locks/{element}", response_model=GameSystemElementLockRead | None,
	operation_id="adminGetGameSystemElementLock")
async def get_element_lock(system_id: UUID, element: str, response: Response, session: SessionDependency) -> GameSystemElementLockRead | None:
	response.headers["Cache-Control"] = "no-store"

	async with _rules_operation(session, write=False):
		return await element_lock_service.get_state(session, system_id, element)


@router.put("/game-systems/{system_id}/locks/{element}", response_model=GameSystemElementLockRead,
	operation_id="adminAcquireGameSystemElementLock", dependencies=[Depends(enforce_csrf)])
async def acquire_element_lock(system_id: UUID, element: str, data: GameSystemElementLockAcquire, response: Response,
	session: SessionDependency, actor_id: ActorDependency) -> GameSystemElementLockRead:
	response.headers["Cache-Control"] = "no-store"

	async with _rules_operation(session, write=True):
		return await element_lock_service.acquire(session, system_id, element, actor_id, data.hold_seconds)


@router.delete("/game-systems/{system_id}/locks/{element}", status_code=204,
	operation_id="adminReleaseGameSystemElementLock", dependencies=[Depends(enforce_csrf)])
async def release_element_lock(system_id: UUID, element: str, response: Response, session: SessionDependency,
	actor_id: ActorDependency) -> Response:
	response.headers["Cache-Control"] = "no-store"

	async with _rules_operation(session, write=True):
		await element_lock_service.release(session, system_id, element, actor_id)

	return Response(status_code=204, headers={"Cache-Control": "no-store"})


# --------------------------------------------------------------------------- #
# Комплект: опубликованная версия системы = правила + механика.
# --------------------------------------------------------------------------- #

@router.post("/game-systems/{system_id}/versions/publish", response_model=GameSystemVersionRead, status_code=201, operation_id="adminPublishGameSystemVersion",
	dependencies=[Depends(enforce_csrf)])
async def publish_system_version(system_id: UUID, data: GameSystemVersionPublish, response: Response, session: SessionDependency) -> GameSystemVersionRead:
	response.headers["Cache-Control"] = "no-store"

	async with _rules_operation(session, write=True):
		return await version_service.publish_system_version(session, system_id, data)


@router.get("/game-systems/{system_id}/versions", response_model=GameSystemVersionPage, operation_id="adminListGameSystemVersions")
async def list_system_versions(system_id: UUID, response: Response, session: SessionDependency, limit: int = 20, before: int | None = None):
	response.headers["Cache-Control"] = "no-store"

	async with _rules_operation(session, write=False):
		return await version_service.list_system_versions(session, system_id, active_only=False, limit=limit, before=before)


@router.get("/game-systems/{system_id}/versions/current", response_model=GameSystemCurrentVersionState, operation_id="adminGetCurrentGameSystemVersion")
async def get_current_version(system_id: UUID, response: Response, session: SessionDependency) -> GameSystemCurrentVersionState:
	response.headers["Cache-Control"] = "no-store"

	async with _rules_operation(session, write=False):
		return await version_service.get_current_version_state(session, system_id)


@router.put("/game-systems/{system_id}/versions/current", response_model=GameSystemVersionRead, operation_id="adminBindCurrentGameSystemVersion",
	dependencies=[Depends(enforce_csrf)])
async def bind_current_version(system_id: UUID, data: GameSystemVersionBind, response: Response, session: SessionDependency) -> GameSystemVersionRead:
	response.headers["Cache-Control"] = "no-store"

	async with _rules_operation(session, write=True):
		return await version_service.bind_current_version(session, system_id, data)


@router.get("/game-systems/{system_id}/versions/{version_id}", response_model=GameSystemVersionRead, operation_id="adminGetGameSystemVersion")
async def get_system_version(system_id: UUID, version_id: UUID, response: Response, session: SessionDependency) -> GameSystemVersionRead:
        response.headers["Cache-Control"] = "no-store"

        async with _rules_operation(session, write=False):
                return await version_service.get_system_version(session, system_id, version_id, active_only=False)


@router.get("/game-systems/{system_id}/published", response_model=GameSystemPublishedDocumentState, operation_id="adminGetGameSystemPublishedDocument")
async def get_published_document(system_id: UUID, response: Response, session: SessionDependency) -> GameSystemPublishedDocumentState:
        response.headers["Cache-Control"] = "no-store"

        async with _rules_operation(session, write=False):
                return await version_service.get_published_document(session, system_id, active_only=False)


@router.get("/game-systems/{system_id}/published/{version_id}", response_model=GameSystemPublishedDocumentState, operation_id="adminGetGameSystemPublishedVersionDocument")
async def get_published_version_document(system_id: UUID, version_id: UUID, response: Response, session: SessionDependency) -> GameSystemPublishedDocumentState:
        response.headers["Cache-Control"] = "no-store"

        async with _rules_operation(session, write=False):
                return await version_service.get_published_document(session, system_id, version_id, active_only=False)