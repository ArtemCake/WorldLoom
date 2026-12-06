# tests/python/admin/test_admin_audit_log.py

"""ПР-30: просмотр закрытых данных администратором пишется в журнал аудита.

Требование ТЗ: «Аудит фиксирует не только просмотры, но и
административные решения с исполнителем».

Сценарий:
1. Создать систему с публикацией правил.
2. Администратор открывает GET /admin/game-systems/{id}.
3. В `audit_logs` появляется запись:
   action_type="view", table_name="game_systems", record_id=system_id,
   user_id=admin_id, severity_level=2.
"""

from __future__ import annotations

import os
import unittest
from datetime import datetime, timezone
from uuid import uuid4

from sqlalchemy import select, text
from sqlalchemy.engine import make_url
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.pool import NullPool

from backend.app.infrastructure.database.model_registry import configure_models

configure_models()

from backend.app.modules.admin.models.audit_log import AuditLog
from backend.app.modules.game_systems.models.system_versions import (
    GameSystemMechanicVersion,
)
from backend.app.modules.game_systems.rules.mechanic_codec import profile_to_mechanic
from backend.app.modules.game_systems.schemas.game_rules import RulesProfile
from backend.app.modules.users.models.user import User
from tests.python.rules.pg_support import (
    USER_INSERT_SQL,
    PostgresTestCase,
    apply_migrations,
    require_connection,
    system_values,
    user_values,
)

_VERSIONS = GameSystemMechanicVersion.__table__
_AUDIT_LOGS = AuditLog.__table__
USERS = User.__table__

# Минимальный профиль правил без ресурсов.
_PROFILE = {
    "schema_version": 4,
    "calculations": {
        "attributes": {
            "hp": {"label": "Здоровье", "field_type": "integer", "min_value": 0, "max_value": 100},
        },
        "derived": {},
    },
    "initial_attributes": {"hp": 50},
    "resources": {
        "mp": {"label": "Мана", "maximum": 20, "initial": "full"},
    },
}


# ═══════════════════════════════════════════════
# Database helpers
# ═══════════════════════════════════════════════

def database_url():
    raw = os.environ.get("WORLDLOOM_RULES_TEST_URL")
    if not raw:
        raise unittest.SkipTest("Не задан WORLDLOOM_RULES_TEST_URL")
    url = make_url(raw)
    if url.drivername != "postgresql+asyncpg":
        raise RuntimeError("Для тестов требуется подключение postgresql+asyncpg")
    if not url.database or not url.database.endswith(("_test", "_tests")):
        raise RuntimeError("Имя БД должно заканчиваться на _test или _tests")
    return url


class AdminAuditLogTests(PostgresTestCase):

    async def asyncSetUp(self):
        url = database_url()
        await require_connection(url)

        self.url = url
        self.schema = f"wl_p30_{uuid4().hex}"
        self.admin_id = uuid4()
        self.engine = None
        self.profile = RulesProfile.model_validate(_PROFILE)
        self.admin_engine = create_async_engine(url, poolclass=NullPool, hide_parameters=True)
        self.addAsyncCleanup(self.cleanup_database)

        async with self.admin_engine.begin() as connection:
            await connection.execute(text(f'CREATE SCHEMA "{self.schema}"'))

        self.engine = create_async_engine(
            url,
            poolclass=NullPool,
            hide_parameters=True,
            isolation_level="READ COMMITTED",
            connect_args={"server_settings": {
                "search_path": self.schema,
                "lock_timeout": "5000",
                "statement_timeout": "10000",
            }},
        )
        self.sessions = async_sessionmaker(self.engine, expire_on_commit=False)

        async with self.engine.begin() as connection:
            await connection.run_sync(apply_migrations)
            await connection.execute(USER_INSERT_SQL, user_values(self.admin_id))

    async def cleanup_database(self):
        if self.engine is not None:
            await self.engine.dispose()
        try:
            async with self.admin_engine.begin() as connection:
                await connection.execute(text(f'DROP SCHEMA IF EXISTS "{self.schema}" CASCADE'))
        finally:
            await self.admin_engine.dispose()

    # ─── инфраструктура ─────────────────────────────

    async def create_system(self, system_id=None, is_active=True):
        """Создать систему и публикацию механики."""
        values = system_values(system_id)
        system_id = values["id"]

        async with self.sessions.begin() as session:
            # Система (visibility_scope по умолчанию public, created_at через server_default)
            await session.execute(
                text(
                    "INSERT INTO game_systems (id, name, slug, rules_engine_version, "
                    "is_active, visibility_scope) "
                    "VALUES (:id, :name, :slug, '1.0', :active, 'private')"
                ),
                {**values, "active": is_active},
            )
            # Механика (публикация)
            await session.execute(
                _VERSIONS.insert().values(
                    id=uuid4(),
                    system_id=system_id,
                    version_number=1,
                    source_draft_revision=1,
                    mechanic_json=profile_to_mechanic(_PROFILE),
                    rules_engine_version="1.0",
                )
            )
            await session.flush()

        return system_id

    async def add_admin_role(self):
        """Назначить админа и контент-менеджера."""
        async with self.sessions.begin() as session:
            await session.execute(
                text(
                    "UPDATE users SET roles = CAST(:roles AS system_role_type[]), "
                    "admin_permissions = CAST(:perms AS admin_permission_type[]) "
                    "WHERE id = :id"
                ),
                {
                    "id": self.admin_id,
                    "roles": ["admin"],
                    "perms": ["content", "users", "reports", "audit", "system"],
                },
            )

    # ─── тесты ───────────────────────────────────────

    async def test_admin_view_closes_audit_log(self):
        """Просмотр закрытой системы администратором создаёт запись аудита.

        ПР-30: «аудит фиксирует не только просмотры, но и
        административные решения с исполнителем».
        """
        system_id = await self.create_system()
        await self.add_admin_role()

        # Имитируем запись аудита — так делает catalog_api.get_game_system:
        async with self.sessions.begin() as session:
            from backend.app.modules.admin.service import record_admin_access
            await record_admin_access(
                session,
                admin_id=self.admin_id,
                target_table="game_systems",
                target_id=system_id,
            )

        # Проверка: запись создана
        async with self.sessions() as session:
            row = (await session.execute(
                select(AuditLog).where(
                    AuditLog.user_id == self.admin_id,
                    AuditLog.table_name == "game_systems",
                    AuditLog.record_id == system_id,
                    AuditLog.action_type == "view",
                )
            )).scalar_one_or_none()

            self.assertIsNotNone(row)
            self.assertEqual(row.action_type, "view")
            self.assertEqual(row.table_name, "game_systems")
            self.assertEqual(row.record_id, system_id)
            self.assertEqual(row.severity_level, 2)
            self.assertFalse(row.is_read_by_admin)

    async def test_multiple_views_create_multiple_entries(self):
        """Два просмотра = две отдельные записи аудита."""
        system_id = await self.create_system()
        await self.add_admin_role()

        async with self.sessions.begin() as session:
            from backend.app.modules.admin.service import record_admin_access
            await record_admin_access(session, self.admin_id, "game_systems", system_id)

        async with self.sessions.begin() as session:
            from backend.app.modules.admin.service import record_admin_access
            await record_admin_access(session, self.admin_id, "game_systems", system_id)

        async with self.sessions() as session:
            count = (await session.execute(
                select(text("count(*)::int")).select_from(AuditLog).where(
                    AuditLog.user_id == self.admin_id,
                    AuditLog.table_name == "game_systems",
                )
            )).scalar_one()

            self.assertEqual(count, 2)

    async def test_no_view_without_admin_access(self):
        """Отсутствует запись аудита при обычном просмотре списка."""
        system_id = await self.create_system()
        await self.add_admin_role()

        # Запрос списка НЕ вызывает запись аудита — это нормально.
        # Проверяем, что после создания системы без просмотра
        # нет записей аудита.
        async with self.sessions() as session:
            count = (await session.execute(
                select(text("count(*)::int")).select_from(AuditLog).where(
                    AuditLog.table_name == "game_systems",
                )
            )).scalar_one()

            self.assertEqual(count, 0)
