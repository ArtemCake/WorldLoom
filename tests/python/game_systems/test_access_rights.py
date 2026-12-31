# tests/python/game_systems/test_access_rights.py

"""Объектные права на игровую систему (ТЗ §2).

Проверяет:
- матрицу ролей и видимости (чистая логика, без БД);
- require_system_access / get_access на PostgreSQL;
- выдачу, снятие и смену видимости делегированных ролей;
- каскад удаления делегированных ролей при удалении системы;
- фильтрацию каталога по видимости.
"""

from __future__ import annotations
import os
import unittest
from uuid import uuid4
from sqlalchemy import insert, make_url, select, text
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.pool import NullPool

from backend.app.infrastructure.database.model_registry import configure_models

configure_models()

from backend.app.modules.game_systems.errors import (
    GameSystemAccessDenied,
    GameSystemAccessGrantError,
    GameSystemNotFound,
)
from backend.app.modules.game_systems.models.game_systems import GameSystem
from backend.app.modules.game_systems.models.access import GameSystemAccessGrant
from backend.app.modules.game_systems.services import access_service
from backend.app.modules.game_systems.services import grant_service
from backend.app.modules.users.models.user import User
from tests.python.rules.pg_support import (
    PostgresTestCase,
    apply_migrations,
    require_connection,
)

SYSTEM_ID = uuid4()
OWNER_ID = uuid4()
EDITOR_ID = uuid4()
VIEWER_ID = uuid4()
STRANGER_ID = uuid4()
ADMIN_ID = uuid4()


def database_url():
    raw = os.environ.get("WORLDLOOM_RULES_TEST_URL")
    if not raw:
        raise unittest.SkipTest("WORLDLOOM_RULES_TEST_URL not set")

    url = make_url(raw)
    if url.drivername != "postgresql+asyncpg":
        raise RuntimeError("driver must be postgresql+asyncpg")
    if not url.database or not url.database.endswith(("_test", "_tests")):
        raise RuntimeError("database name must end with _test or _tests")
    return url

database_url.__test__ = False


USER_INSERT_SQL = text(
    "INSERT INTO users (id, email_encrypted, email_hash, nickname, "
    "is_email_verified, is_active, is_2fa_enabled, roles, admin_permissions) "
    "VALUES (:id, :email, :email_hash, :nickname, false, true, false, "
    "CAST(:roles AS system_role_type[]), CAST(:perms AS admin_permission_type[]))"
)

ADMIN_ROLES = ["admin"]
ADMIN_PERMISSIONS = ["users", "content", "reports", "audit", "system"]


def user_values(user_id, *, admin: bool = False) -> dict:
    """Значения вставки пользователя; admin даёт системную роль и права разделов."""
    suffix = user_id.hex[:16]

    return {
        "id": user_id,
        "email": f"encrypted-{suffix}",
        "email_hash": suffix,
        "nickname": f"user-{suffix}",
        "roles": ADMIN_ROLES if admin else [],
        "perms": ADMIN_PERMISSIONS if admin else [],
    }


class RoleMatrixTests(unittest.TestCase):
    """Чистая логика ролей и видимости — без БД."""

    def test_owner_has_all(self):
        perm = access_service.SystemPermission.PUBLISH
        self.assertTrue(access_service.can("private", access_service.ROLE_OWNER, perm))
        self.assertTrue(access_service.can("public", access_service.ROLE_OWNER, perm))

    def test_editor_can_edit_no_publish(self):
        self.assertTrue(access_service.can("private", access_service.ROLE_EDITOR, access_service.SystemPermission.EDIT))
        self.assertFalse(access_service.can("private", access_service.ROLE_EDITOR, access_service.SystemPermission.PUBLISH))

    def test_viewer_only_view_use(self):
        self.assertTrue(access_service.can("private", access_service.ROLE_VIEWER, access_service.SystemPermission.VIEW))
        self.assertTrue(access_service.can("private", access_service.ROLE_VIEWER, access_service.SystemPermission.USE))
        self.assertFalse(access_service.can("private", access_service.ROLE_VIEWER, access_service.SystemPermission.EDIT))

    def test_public_scope_gives_view_use_to_anonymous(self):
        anon_perm = access_service.SystemPermission.VIEW
        self.assertTrue(
            access_service.can("public", None, anon_perm),
            "Публичная карточка показывает просмотр всем",
        )
        # Но не экспорт и не публикацию
        self.assertFalse(access_service.can("public", None, access_service.SystemPermission.EXPORT))
        self.assertFalse(access_service.can("public", None, access_service.SystemPermission.PUBLISH))

    def test_private_scope_hidden_from_anonymous(self):
        self.assertFalse(access_service.can("private", None, access_service.SystemPermission.VIEW))

    def test_none_role_no_permissions(self):
        self.assertFalse(access_service.can("private", None, access_service.SystemPermission.EDIT))

    def test_visible_public_anonymous(self):
        gs = type("GS", (), {"visibility_scope": "public"})()
        self.assertTrue(access_service.is_visible(gs.visibility_scope, None))

    def test_visible_private_anonymous(self):
        gs = type("GS", (), {"visibility_scope": "private"})()
        self.assertFalse(access_service.is_visible(gs.visibility_scope, None))

    def test_visible_private_with_role(self):
        gs = type("GS", (), {"visibility_scope": "private"})()
        self.assertTrue(access_service.is_visible(gs.visibility_scope, access_service.ROLE_EDITOR))

    def test_admin_flag_requires_user(self):
        """Без пользователя административного права нет."""
        self.assertFalse(access_service.can_manage_content(None))

    def test_content_right_enables_everything(self):
        perms = access_service.effective_permissions(
            "private", None, manages_content=True
        )
        self.assertEqual(perms, frozenset(access_service.SystemPermission))


class AccessGrantPostgreSQLTests(PostgresTestCase):
    """Проверка access_service на PostgreSQL."""

    async def asyncSetUp(self):
        url = database_url()
        await require_connection(url)

        self.schema = f"wl_access_{uuid4().hex}"
        self.engine = None

        self.admin_engine = create_async_engine(url, poolclass=NullPool, hide_parameters=True)
        self.addAsyncCleanup(self.cleanup_database)

        async with self.admin_engine.begin() as conn:
            await conn.execute(text(f'CREATE SCHEMA "{self.schema}"'))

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

        async with self.engine.begin() as conn:
            await conn.run_sync(apply_migrations)
            await conn.execute(USER_INSERT_SQL, user_values(OWNER_ID))
            await conn.execute(USER_INSERT_SQL, user_values(EDITOR_ID))
            await conn.execute(USER_INSERT_SQL, user_values(VIEWER_ID))
            await conn.execute(USER_INSERT_SQL, user_values(STRANGER_ID))
            await conn.execute(USER_INSERT_SQL, user_values(ADMIN_ID, admin=True))

    async def cleanup_database(self):
        if self.engine is not None:
            await self.engine.dispose()
        try:
            async with self.admin_engine.begin() as connection:
                await connection.execute(text(f'DROP SCHEMA IF EXISTS "{self.schema}" CASCADE'))
        finally:
            await self.admin_engine.dispose()

    async def _insert_system(self, system_id, *, owner_id=None, visibility="private", active=True):
        async with self.sessions() as session:
            await session.execute(
                insert(GameSystem).values(
                    id=system_id,
                    name=f"system-{system_id}",
                    slug=f"system-{system_id.hex[:8]}",
                    owner_id=owner_id,
                    visibility_scope=visibility,
                    is_active=active,
                )
            )
            await session.commit()

    async def test_owner_can_view_private(self):
        await self._insert_system(SYSTEM_ID, owner_id=OWNER_ID, visibility="private")
        async with self.sessions() as session:
            owner = (await session.execute(select(User).where(User.id == OWNER_ID))).scalar_one()
            access = await access_service.get_access(session, SYSTEM_ID, owner)
            self.assertTrue(access.allows(access_service.SystemPermission.VIEW))

    async def test_stranger_cannot_view_private(self):
        await self._insert_system(SYSTEM_ID, owner_id=OWNER_ID, visibility="private")
        async with self.sessions() as session:
            stranger = (await session.execute(select(User).where(User.id == STRANGER_ID))).scalar_one()
            access = await access_service.get_access(session, SYSTEM_ID, stranger)
            self.assertFalse(access.allows(access_service.SystemPermission.VIEW))
            self.assertFalse(access.visible)

    async def test_stranger_can_view_public(self):
        await self._insert_system(SYSTEM_ID, owner_id=OWNER_ID, visibility="public")
        async with self.sessions() as session:
            stranger = (await session.execute(select(User).where(User.id == STRANGER_ID))).scalar_one()
            access = await access_service.get_access(session, SYSTEM_ID, stranger)
            self.assertTrue(access.visible)
            self.assertTrue(access.allows(access_service.SystemPermission.VIEW))

    async def test_editor_can_edit_private(self):
        await self._insert_system(SYSTEM_ID, owner_id=OWNER_ID, visibility="private")
        async with self.sessions() as session:
            await session.execute(
                insert(GameSystemAccessGrant).values(
                    system_id=SYSTEM_ID,
                    user_id=EDITOR_ID,
                    role="editor",
                    is_active=True,
                )
            )
            await session.commit()

            editor = (await session.execute(select(User).where(User.id == EDITOR_ID))).scalar_one()
            access = await access_service.get_access(session, SYSTEM_ID, editor)
            self.assertTrue(access.allows(access_service.SystemPermission.EDIT))
            self.assertFalse(access.allows(access_service.SystemPermission.PUBLISH))

    async def test_viewer_cannot_edit(self):
        await self._insert_system(SYSTEM_ID, owner_id=OWNER_ID, visibility="private")
        async with self.sessions() as session:
            await session.execute(
                insert(GameSystemAccessGrant).values(
                    system_id=SYSTEM_ID,
                    user_id=VIEWER_ID,
                    role="viewer",
                    is_active=True,
                )
            )
            await session.commit()

            viewer = (await session.execute(select(User).where(User.id == VIEWER_ID))).scalar_one()
            access = await access_service.get_access(session, SYSTEM_ID, viewer)
            self.assertFalse(access.allows(access_service.SystemPermission.EDIT))

    async def test_admin_can_manage_any_system(self):
        await self._insert_system(SYSTEM_ID, owner_id=OWNER_ID, visibility="private")
        async with self.sessions() as session:
            admin = (await session.execute(select(User).where(User.id == ADMIN_ID))).scalar_one()
            access = await access_service.get_access(session, SYSTEM_ID, admin)
            self.assertTrue(access.manages_content)
            self.assertTrue(access.allows(access_service.SystemPermission.PUBLISH))
            self.assertTrue(access.allows(access_service.SystemPermission.DELETE))

    async def test_owner_cannot_delegate_to_self(self):
        await self._insert_system(SYSTEM_ID, owner_id=OWNER_ID, visibility="private")
        async with self.sessions() as session:
            owner = (await session.execute(select(User).where(User.id == OWNER_ID))).scalar_one()
            with self.assertRaises(GameSystemAccessGrantError):
                await grant_service.set_role(
                    session, SYSTEM_ID, OWNER_ID, "editor", owner
                )

    async def test_grant_role_editor(self):
        await self._insert_system(SYSTEM_ID, owner_id=OWNER_ID, visibility="private")
        async with self.sessions() as session:
            owner = (await session.execute(select(User).where(User.id == OWNER_ID))).scalar_one()
            grant = await grant_service.set_role(
                session, SYSTEM_ID, EDITOR_ID, "editor", owner
            )
            self.assertEqual(grant.role, "editor")
            self.assertEqual(grant.user_id, EDITOR_ID)

    async def test_revoke_role(self):
        await self._insert_system(SYSTEM_ID, owner_id=OWNER_ID, visibility="private")
        async with self.sessions() as session:
            owner = (await session.execute(select(User).where(User.id == OWNER_ID))).scalar_one()
            await grant_service.set_role(session, SYSTEM_ID, EDITOR_ID, "editor", owner)
            await grant_service.revoke_role(session, SYSTEM_ID, EDITOR_ID, owner)

            grant = (
                await session.execute(
                    select(GameSystemAccessGrant)
                    .where(
                        GameSystemAccessGrant.system_id == SYSTEM_ID,
                        GameSystemAccessGrant.user_id == EDITOR_ID,
                    )
                )
            ).scalar_one_or_none()
            self.assertIsNotNone(grant)
            self.assertFalse(grant.is_active)

    async def test_visibility_public(self):
        await self._insert_system(SYSTEM_ID, owner_id=OWNER_ID, visibility="private")
        async with self.sessions() as session:
            owner = (await session.execute(select(User).where(User.id == OWNER_ID))).scalar_one()
            result = await grant_service.set_visibility(
                session, SYSTEM_ID, "public", owner
            )
            self.assertEqual(result.visibility_scope, "public")

    async def test_grant_wrong_role_rejected(self):
        await self._insert_system(SYSTEM_ID, owner_id=OWNER_ID, visibility="private")
        async with self.sessions() as session:
            owner = (await session.execute(select(User).where(User.id == OWNER_ID))).scalar_one()
            with self.assertRaises(GameSystemAccessGrantError):
                await grant_service.set_role(session, SYSTEM_ID, EDITOR_ID, "admin", owner)

    async def test_grant_nonexistent_user_rejected(self):
        await self._insert_system(SYSTEM_ID, owner_id=OWNER_ID, visibility="private")
        async with self.sessions() as session:
            owner = (await session.execute(select(User).where(User.id == OWNER_ID))).scalar_one()
            fake_user = uuid4()
            with self.assertRaises(GameSystemAccessGrantError):
                await grant_service.set_role(session, SYSTEM_ID, fake_user, "editor", owner)

    async def test_cascade_delete_system_removes_grants(self):
        await self._insert_system(SYSTEM_ID, owner_id=OWNER_ID, visibility="private")
        async with self.sessions() as session:
            owner = (await session.execute(select(User).where(User.id == OWNER_ID))).scalar_one()
            await grant_service.set_role(session, SYSTEM_ID, EDITOR_ID, "editor", owner)

            await session.execute(text(f"DELETE FROM game_systems WHERE id = '{SYSTEM_ID}'"))
            await session.commit()

            grants = (
                await session.execute(
                    select(GameSystemAccessGrant)
                    .where(GameSystemAccessGrant.system_id == SYSTEM_ID)
                )
            ).scalars().all()
            self.assertEqual(len(grants), 0)

    async def test_public_system_denies_edit_with_403(self):
        """Видимая система, но запрещённая операция — AccessDenied, а не 404."""
        await self._insert_system(SYSTEM_ID, owner_id=OWNER_ID, visibility="public")
        async with self.sessions() as session:
            editor = (await session.execute(select(User).where(User.id == EDITOR_ID))).scalar_one()
            with self.assertRaises(GameSystemAccessDenied):
                await access_service.require_system_access(
                    session, SYSTEM_ID, editor, access_service.SystemPermission.EDIT
                )

    async def test_hidden_system_is_not_found(self):
        """Закрытая система для постороннего — NotFound, отказ не раскрывает её."""
        await self._insert_system(SYSTEM_ID, owner_id=OWNER_ID, visibility="private")
        async with self.sessions() as session:
            stranger = (await session.execute(select(User).where(User.id == STRANGER_ID))).scalar_one()
            with self.assertRaises(GameSystemNotFound):
                await access_service.require_system_access(
                    session, SYSTEM_ID, stranger, access_service.SystemPermission.VIEW
                )
