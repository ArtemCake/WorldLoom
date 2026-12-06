# tests/python/game_systems/test_copy_derive.py

"""Независимая копия и связанная производная системы (ПР-49, ТЗ §14.1).

ТЗ разделяет два результата работы с чужой системой и требует проверить их
до и после архивирования оригинала:

* независимая копия живёт отдельно: свои черновики, свой владелец,
  приватная видимость, права на оригинал она не даёт;
* производная хранит связь с источником, и связь обязана пережить
  закрытие или архивирование оригинала;
* закрытие оригинала запрещает новые копии и производные, но не трогает
  прежние связи, а опубликованные и закрытые версии оригинала через
  созданную карточку не раскрываются.

Отдельно проверяется, что глобальные уникальности названия и кода карточки
не ломают повтор операции и что занятая явная пара отклоняется.
"""

from __future__ import annotations
import os
import unittest
from uuid import uuid4

from sqlalchemy import func, insert, select, text, update
from sqlalchemy.engine import make_url
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.pool import NullPool

from backend.app.infrastructure.database.model_registry import configure_models
from backend.app.modules.game_systems import errors
from backend.app.modules.game_systems.models.access import GameSystemAccessGrant
from backend.app.modules.game_systems.models.game_systems import GameSystem
from backend.app.modules.game_systems.models.system_versions import (
    GameSystemMechanicDraft,
    GameSystemMechanicVersion,
    GameSystemTextDraft,
)
from backend.app.modules.game_systems.services import access_service, copy_service, delete_service
from backend.app.modules.users.models.user import User
from tests.python.rules.pg_support import (
    USER_INSERT_SQL,
    PostgresTestCase,
    apply_migrations,
    require_connection,
    system_values,
    user_values,
)


configure_models()


_SYSTEMS = GameSystem.__table__
_GRANTS = GameSystemAccessGrant.__table__
_MECHANIC_DRAFTS = GameSystemMechanicDraft.__table__
_TEXT_DRAFTS = GameSystemTextDraft.__table__
_MECHANIC_VERSIONS = GameSystemMechanicVersion.__table__

_MECHANIC = {
    "schema_version": 1,
    "calculations": {"attributes": {}, "derived": {}},
    "initial_attributes": {},
    "resources": {},
}
_TEXT = {"schema_version": 1, "chapters": []}


def database_url():
    raw = os.environ.get("WORLDLOOM_RULES_TEST_URL")

    if not raw:
        raise unittest.SkipTest("Нет WORLDLOOM_RULES_TEST_URL; PostgreSQL-проверки пропущены")

    url = make_url(raw)

    if url.drivername != "postgresql+asyncpg":
        raise RuntimeError("Для тестов требуется подключение postgresql+asyncpg")

    if not url.database or not url.database.endswith(("_test", "_tests")):
        raise RuntimeError("Имя отдельной тестовой БД должно заканчиваться на _test или _tests")

    return url


class CopyDerivePostgreSQLTests(PostgresTestCase):
    """Копия и производная на PostgreSQL: права, связи и перенос черновиков."""

    async def asyncSetUp(self):
        url = database_url()
        await require_connection(url)

        self.schema = f"wl_copydrv_{uuid4().hex}"
        self.owner_id = uuid4()
        self.editor_id = uuid4()
        self.viewer_id = uuid4()
        self.system_id = uuid4()
        self.engine = None
        self.admin_engine = create_async_engine(url, poolclass=NullPool, hide_parameters=True)
        self.addAsyncCleanup(self.cleanup_database)

        async with self.admin_engine.begin() as connection:
            await connection.execute(text(f'CREATE SCHEMA "{self.schema}"'))

        self.engine = create_async_engine(
            url,
            poolclass=NullPool,
            hide_parameters=True,
            isolation_level="READ COMMITTED",
            connect_args={
                "server_settings": {
                    "search_path": self.schema,
                    "lock_timeout": "5000",
                    "statement_timeout": "10000",
                }
            },
        )
        self.sessions = async_sessionmaker(self.engine, expire_on_commit=False)

        async with self.engine.begin() as connection:
            await connection.run_sync(apply_migrations)

            for identifier in (self.owner_id, self.editor_id, self.viewer_id):
                await connection.execute(USER_INSERT_SQL, user_values(identifier))

            values = system_values(system_id=self.system_id)
            await connection.execute(
                insert(_SYSTEMS).values(
                    id=values["id"],
                    name=values["name"],
                    slug=values["slug"],
                    rules_engine_version="1.0",
                    owner_id=self.owner_id,
                    visibility_scope="private",
                    is_active=True,
                )
            )

    async def cleanup_database(self):
        if self.engine is not None:
            await self.engine.dispose()

        try:
            async with self.admin_engine.begin() as connection:
                await connection.execute(text(f'DROP SCHEMA IF EXISTS "{self.schema}" CASCADE'))
        finally:
            await self.admin_engine.dispose()

    # ---------- инфраструктура ----------

    async def act(self, operation, system_id, actor_id, **kwargs):
        """Выполнить операцию в одной транзакции и закрыть её безусловно.

        Выход из ``async with`` обязателен: оставленное соединение с
        блокировками навесит ``DROP SCHEMA`` в очистке.
        """
        async with self.sessions.begin() as session:
            user = None if actor_id is None else await session.get(User, actor_id)

            return await operation(session, system_id, user, **kwargs)

    async def copy(self, system_id, actor_id, **kwargs):
        return await self.act(copy_service.copy_system, system_id, actor_id, **kwargs)

    async def derive(self, system_id, actor_id, **kwargs):
        return await self.act(copy_service.derive_system, system_id, actor_id, **kwargs)

    async def grant(self, user_id, role):
        async with self.sessions.begin() as session:
            await session.execute(
                insert(_GRANTS).values(
                    id=uuid4(),
                    system_id=self.system_id,
                    user_id=user_id,
                    role=role,
                    granted_by=self.owner_id,
                    is_active=True,
                )
            )

    async def seed_draft(self, *, mechanic=None, text_json=None):
        """Создать рабочие черновики системы."""
        async with self.sessions.begin() as session:
            await session.execute(
                insert(_MECHANIC_DRAFTS).values(
                    id=uuid4(),
                    system_id=self.system_id,
                    mechanic_json=mechanic or _MECHANIC,
                    revision=1,
                )
            )
            await session.execute(
                insert(_TEXT_DRAFTS).values(
                    id=uuid4(),
                    system_id=self.system_id,
                    text_json=text_json or _TEXT,
                    revision=1,
                )
            )

    async def publish_mechanic(self, system_id, *, version_number=1):
        """Записать опубликованный снимок механики (INSERT разрешён защитой)."""
        async with self.sessions.begin() as session:
            await session.execute(
                insert(_MECHANIC_VERSIONS).values(
                    id=uuid4(),
                    system_id=system_id,
                    version_number=version_number,
                    source_draft_revision=1,
                    mechanic_json=_MECHANIC,
                    rules_engine_version="1.0",
                )
            )

    async def system_row(self, system_id):
        async with self.sessions() as session:
            return (
                await session.execute(select(_SYSTEMS).where(_SYSTEMS.c.id == system_id))
            ).mappings().one()

    async def mechanic_draft(self, system_id):
        async with self.sessions() as session:
            return (
                await session.execute(
                    select(_MECHANIC_DRAFTS).where(_MECHANIC_DRAFTS.c.system_id == system_id)
                )
            ).mappings().one_or_none()

    async def count(self, table, system_id):
        async with self.sessions() as session:
            return (
                await session.execute(
                    select(func.count()).select_from(table).where(table.c.system_id == system_id)
                )
            ).scalar_one()

    async def origin_count(self, system_id):
        """Сколько карточек ссылаются на эту как на источник."""
        async with self.sessions() as session:
            return (
                await session.execute(
                    select(func.count())
                    .select_from(_SYSTEMS)
                    .where(_SYSTEMS.c.origin_system_id == system_id)
                )
            ).scalar_one()

    async def set_active(self, system_id, *, active):
        """Снять с публикации (архивировать) или вернуть карточку."""
        async with self.sessions.begin() as session:
            await session.execute(
                update(_SYSTEMS).where(_SYSTEMS.c.id == system_id).values(is_active=active)
            )

    async def set_visibility(self, system_id, scope):
        async with self.sessions.begin() as session:
            await session.execute(
                update(_SYSTEMS).where(_SYSTEMS.c.id == system_id).values(visibility_scope=scope)
            )

    # ---------- независимость копии ----------

    async def test_copy_creates_independent_private_card(self):
        """Копия — своя карточка: владелец, приватность и перенесённый черновик."""
        await self.seed_draft()

        result = await self.copy(self.system_id, self.owner_id)

        self.assertNotEqual(result.system_id, self.system_id)
        self.assertEqual(result.origin_system_id, self.system_id)
        self.assertEqual(result.origin_kind, "copy")
        self.assertEqual(result.visibility_scope, "private")
        self.assertEqual(result.draft_revision, 1)

        card = await self.system_row(result.system_id)
        self.assertEqual(card["owner_id"], self.owner_id)
        self.assertEqual(card["origin_system_id"], self.system_id)
        self.assertEqual(card["origin_kind"], "copy")
        # Название и код обязан дать новый: уникальности карточки глобальны.
        self.assertNotEqual(card["name"], (await self.system_row(self.system_id))["name"])
        self.assertNotEqual(card["slug"], (await self.system_row(self.system_id))["slug"])
        self.assertIn("-copy", card["slug"])

        # Черновик перенесён и стал самостоятельным: основы движка у копии нет.
        draft = await self.mechanic_draft(result.system_id)
        self.assertEqual(draft["mechanic_json"], _MECHANIC)
        self.assertIsNone(draft["engine_version_id"])
        self.assertIsNone(draft["mechanic_overrides_json"])
        self.assertEqual(await self.count(_TEXT_DRAFTS, result.system_id), 1)

        # Оригинал не изменён операцией: происхождение не появилось.
        self.assertEqual(await self.origin_count(self.system_id), 1)
        self.assertIsNone((await self.system_row(self.system_id))["origin_system_id"])

    async def test_derive_keeps_link_to_source(self):
        """Производная открыто хранит связь с источником."""
        await self.seed_draft()

        result = await self.derive(self.system_id, self.owner_id)

        self.assertEqual(result.origin_kind, "derive")
        self.assertEqual(result.origin_system_id, self.system_id)

        card = await self.system_row(result.system_id)
        self.assertEqual(card["origin_kind"], "derive")
        self.assertIn("-derive", card["slug"])

    async def test_copy_of_source_without_draft_creates_card_only(self):
        """У системы без черновика копия создаётся без черновиков."""
        result = await self.copy(self.system_id, self.owner_id)

        self.assertIsNone(result.draft_revision)
        self.assertIsNone(await self.mechanic_draft(result.system_id))
        self.assertEqual(await self.count(_TEXT_DRAFTS, result.system_id), 0)

    # ---------- права ----------

    async def test_editor_may_copy_and_derive(self):
        """Редактор имеет оба права матрицы §2 и создаёт обе карточки."""
        await self.seed_draft()
        await self.grant(self.editor_id, "editor")

        copied = await self.copy(self.system_id, self.editor_id)
        derived = await self.derive(self.system_id, self.editor_id)

        self.assertEqual(copied.origin_kind, "copy")
        self.assertEqual(derived.origin_kind, "derive")
        # Созданное принадлежит редактору, а не владельцу оригинала.
        self.assertEqual((await self.system_row(copied.system_id))["owner_id"], self.editor_id)
        self.assertEqual((await self.system_row(derived.system_id))["owner_id"], self.editor_id)

    async def test_viewer_gets_neither_right(self):
        """Зритель не получает ни копию, ни производную."""
        await self.grant(self.viewer_id, "viewer")

        with self.assertRaises(errors.GameSystemAccessDenied):
            await self.copy(self.system_id, self.viewer_id)

        with self.assertRaises(errors.GameSystemAccessDenied):
            await self.derive(self.system_id, self.viewer_id)

    async def test_public_scope_does_not_grant_copy(self):
        """Публичность даёт только просмотр и использование.

        Система сделана публичной, поэтому отказ обязан быть именно по праву,
        а не по невидимости карточки.
        """
        await self.set_visibility(self.system_id, "public")

        with self.assertRaises(errors.GameSystemAccessDenied):
            await self.copy(self.system_id, self.viewer_id)

        # Анониму копирование запрещено тем же порядком.
        with self.assertRaises(errors.GameSystemAccessDenied):
            await self.copy(self.system_id, None)

    async def test_copy_does_not_transfer_source_ownership(self):
        """Копия не «занимает» оригинал: роль в источнике остаётся прежней."""
        await self.seed_draft()
        await self.grant(self.editor_id, "editor")

        await self.copy(self.system_id, self.editor_id)

        async with self.sessions() as session:
            editor = await session.get(User, self.editor_id)
            access = await access_service.get_access(session, self.system_id, editor)

        self.assertEqual(access.role, "editor")
        self.assertFalse(access.is_owner)

    # ---------- закрытие и архивирование оригинала ----------

    async def test_archived_source_refuses_new_copy_and_derive(self):
        """Закрытый оригинал недоступен для новых операций (§14.1)."""
        await self.seed_draft()
        await self.set_active(self.system_id, active=False)

        with self.assertRaises(errors.GameSystemNotFound):
            await self.copy(self.system_id, self.owner_id)

        with self.assertRaises(errors.GameSystemNotFound):
            await self.derive(self.system_id, self.owner_id)

        # Отказ не создал ни одной карточки, связанной с оригиналом.
        self.assertEqual(await self.origin_count(self.system_id), 0)

    async def test_links_survive_archiving_of_source(self):
        """Прежние связи переживают архивирование оригинала."""
        await self.seed_draft()
        copied = await self.copy(self.system_id, self.owner_id)
        derived = await self.derive(self.system_id, self.owner_id)

        await self.set_active(self.system_id, active=False)

        for created in (copied, derived):
            card = await self.system_row(created.system_id)
            self.assertEqual(card["origin_system_id"], self.system_id, "Связь потеряна после архивирования")
            self.assertTrue(card["is_active"], "Созданная карточка не обязана гаснуть вместе с оригиналом")

    async def test_derivative_keeps_source_after_deletion_attempt(self):
        """Оригинал с производной не удаляется молча: связь защищена схемой.

        Удаление допускает только свободную систему; ссылка происхождения
        входит в число внешних ключей, поэтому операция отклоняется
        разборчиво, а связь остаётся.
        """
        await self.derive(self.system_id, self.owner_id)

        with self.assertRaises(errors.GameSystemDeletionBlocked) as caught:
            async with self.sessions.begin() as session:
                await delete_service.delete_game_system(session, self.system_id)

        self.assertTrue(
            any("game_systems" in blocker for blocker in caught.exception.blockers),
            f"Ожидалась блокировка по связи происхождения: {caught.exception.blockers}",
        )

        async with self.sessions() as session:
            created = (
                await session.execute(
                    select(_SYSTEMS.c.origin_system_id).where(_SYSTEMS.c.origin_system_id == self.system_id)
                )
            ).scalar_one()

        self.assertEqual(created, self.system_id)

    # ---------- версии оригинала не раскрываются ----------

    async def test_source_versions_are_not_carried_to_copy(self):
        """Копия не получает опубликованные версии и не следит за оригиналом."""
        await self.seed_draft()
        await self.publish_mechanic(self.system_id)

        result = await self.copy(self.system_id, self.owner_id)

        self.assertEqual(await self.count(_MECHANIC_VERSIONS, self.system_id), 1)
        self.assertEqual(await self.count(_MECHANIC_VERSIONS, result.system_id), 0)

        # Правка оригинала после копирования не касается копии.
        changed = dict(_MECHANIC, resources={"changed": True})
        async with self.sessions.begin() as session:
            await session.execute(
                update(_MECHANIC_DRAFTS)
                .where(_MECHANIC_DRAFTS.c.system_id == self.system_id)
                .values(mechanic_json=changed)
            )

        self.assertEqual((await self.mechanic_draft(result.system_id))["mechanic_json"], _MECHANIC)
        self.assertEqual((await self.mechanic_draft(self.system_id))["mechanic_json"], changed)

    # ---------- уникальности карточки ----------

    async def test_repeated_operation_increments_names(self):
        """Повтор операции не требует ручного переименования."""
        await self.seed_draft()
        source = await self.system_row(self.system_id)

        first = await self.copy(self.system_id, self.owner_id)
        second = await self.copy(self.system_id, self.owner_id)

        self.assertNotEqual(first.system_id, second.system_id)
        self.assertNotEqual(first.name, second.name)
        self.assertNotEqual(first.slug, second.slug)
        self.assertNotEqual(first.name, source["name"])
        self.assertNotEqual(second.slug, source["slug"])

    async def test_explicit_taken_identifiers_are_refused(self):
        """Явно занятое название или код отклоняются, а не подменяются."""
        await self.seed_draft()
        source = await self.system_row(self.system_id)

        with self.assertRaises(errors.GameSystemRulesConflict):
            await self.copy(self.system_id, self.owner_id, name=source["name"])

        with self.assertRaises(errors.GameSystemRulesConflict):
            await self.copy(self.system_id, self.owner_id, slug=source["slug"])

        # Отказ не оставил карточки.
        async with self.sessions() as session:
            cards = (await session.execute(select(func.count()).select_from(_SYSTEMS))).scalar_one()

        self.assertEqual(cards, 1)


class CopyDeriveRouteTests(unittest.TestCase):
    """HTTP-слой: маршруты существуют, пишут и защищены CSRF."""

    def routes(self):
        from backend.app.modules.game_systems.routers.systems import router

        return {
            route.operation_id: route
            for route in router.routes
            if getattr(route, "operation_id", None) in {"copyGameSystem", "deriveGameSystem"}
        }

    def test_routes_exist_with_created_status(self):
        routes = self.routes()

        self.assertEqual(set(routes), {"copyGameSystem", "deriveGameSystem"})

        for operation_id, route in routes.items():
            self.assertEqual(route.methods, {"POST"}, operation_id)
            self.assertEqual(route.status_code, 201, operation_id)
            self.assertIn("/items/{system_id}/", route.path, operation_id)

    def test_write_routes_depend_on_csrf(self):
        from backend.app.web.csrf import enforce_csrf

        for operation_id, route in self.routes().items():
            keys = {
                getattr(dependency.call, "__name__", None)
                for dependency in route.dependant.dependencies
            }
            self.assertIn("enforce_csrf", keys, operation_id)


if __name__ == "__main__":
    unittest.main()
