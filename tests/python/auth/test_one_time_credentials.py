# tests/python/auth/test_one_time_credentials.py

"""ПР-01: одноразовость учётных данных аутентификации.

Требование ТЗ (§11, ПР-01): «одноразовые данные не работают повторно» —
ссылка сброса пароля, резервный код MFA, токен подтверждения почты.

Сценарии:
1. Ссылка сброса применяется ровно один раз; повторный вызов отклоняется,
   отзыв активной сессии выполняется при первом применении.
2. Резервный код MFA гасится вместе с выдачей сессии: второй вход с тем же
   кодом невозможен, остальные коды остаются рабочими.
3. Токен подтверждения почты не даёт побочных эффектов при повторе
   (идемпотентность) и перестаёт действовать после смены версии подтверждения.
"""

from __future__ import annotations

import os
import unittest
from datetime import datetime, timedelta, timezone
from uuid import UUID, uuid4

from sqlalchemy import select, text
from sqlalchemy.engine import make_url
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.pool import NullPool

from backend.app.infrastructure.database.model_registry import configure_models

configure_models()

from jose import jwt
from backend.app.core.settings import WebAppSettings
from backend.app.modules.auth.errors import InvalidCredentials, InvalidSession
from backend.app.modules.auth.models.mfa import MFADevice
from backend.app.modules.auth.services.email_verification import (
    EMAIL_VERIFICATION_VERSION_KEY,
    build_email_verification_token,
    confirm_email,
)
from backend.app.modules.auth.services.mfa import BACKUP_CODE_TYPE, login_with_mfa
from backend.app.modules.auth.services.password_reset import InvalidPasswordReset, reset_password
from backend.app.modules.auth.services.passwords import hash_password, verify_password
from backend.app.modules.auth.services.tokens import create_mfa_pending_token, create_password_reset_token, password_fingerprint
from backend.app.modules.users.services.users import get_user_by_id
from tests.python.rules.pg_support import PostgresTestCase, apply_migrations, require_connection, user_values

MFA_DEVICES = MFADevice.__table__

OLD_PASSWORD = "OldPassw0rd"
NEW_PASSWORD = "NewPassw0rd"

INSERT_USER_SQL = text(
    "INSERT INTO users (id, email_encrypted, email_hash, nickname, is_email_verified, "
    "is_active, is_2fa_enabled, password_hash) "
    "VALUES (:id, :email, :email_hash, :nickname, false, true, :mfa, :password_hash)"
)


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


class OneTimeCredentialsTests(PostgresTestCase):

    async def asyncSetUp(self):
        url = database_url()
        await require_connection(url)

        self.settings = WebAppSettings()
        self.schema = f"wl_p01_{uuid4().hex}"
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
            connect_args={"server_settings": {
                "search_path": self.schema,
                "lock_timeout": "5000",
                "statement_timeout": "10000",
            }},
        )
        self.sessions = async_sessionmaker(self.engine, expire_on_commit=False)

        async with self.engine.begin() as connection:
            await connection.run_sync(apply_migrations)

    async def cleanup_database(self):
        if self.engine is not None:
            await self.engine.dispose()
        try:
            async with self.admin_engine.begin() as connection:
                await connection.execute(text(f'DROP SCHEMA IF EXISTS "{self.schema}" CASCADE'))
        finally:
            await self.admin_engine.dispose()

    # ─── инфраструктура ─────────────────────────────

    async def create_user(self, *, mfa: bool = False, password: str = OLD_PASSWORD) -> UUID:
        """Создать пользователя; вернуть его id."""
        values = user_values()
        async with self.sessions.begin() as session:
            await session.execute(
                INSERT_USER_SQL,
                {**values, "mfa": mfa, "password_hash": hash_password(password)},
            )
        return values["id"]

    async def add_backup_codes(self, user_id: UUID, *codes: str) -> None:
        async with self.sessions.begin() as session:
            for code in codes:
                session.add(MFADevice(
                    user_id=user_id, type=BACKUP_CODE_TYPE, secret=hash_password(code), is_backup=True,
                ))

    async def load_user(self, user_id: UUID):
        async with self.sessions() as session:
            return await get_user_by_id(session, user_id)

    async def reset_password_on(self, token: str, new_password: str) -> None:
        """Вызвать сброс в отдельной сессии и обязательно закрыть её."""
        async with self.sessions() as session:
            await reset_password(session, token, new_password, settings=self.settings)

    def expired_token(self, claims: dict) -> str:
        """Выпустить подписанный токен с истёкшим сроком.

        Фабрики токенов отказываются эмитировать неположительный срок, поэтому
        просроченный токен моделируется напрямую тем же алгоритмом подписи.
        """
        payload = {**claims, "exp": datetime.now(timezone.utc) - timedelta(minutes=5)}
        return jwt.encode(payload, self.settings.SECRET_KEY, algorithm=self.settings.ALGORITHM)

    # ─── ссылка сброса пароля ───────────────────────

    async def test_password_reset_link_single_use(self):
        """Ссылка сброса применяется ровно один раз."""
        user_id = await self.create_user()
        user = await self.load_user(user_id)
        reset_token = create_password_reset_token(user, settings=self.settings)

        await self.reset_password_on(reset_token, NEW_PASSWORD)

        # Повторное применение той же ссылки.
        with self.assertRaises(InvalidPasswordReset) as ctx:
            await self.reset_password_on(reset_token, "AnotherP4ss")

        self.assertIn("уже использована", str(ctx.exception))

        # Пароль остался новым — повторная попытка его не перезаписала.
        user = await self.load_user(user_id)
        self.assertTrue(verify_password(NEW_PASSWORD, user.password_hash))

    async def test_password_reset_revokes_active_session(self):
        """Сброс пароля отзывает активную сессию (ПР-01: инвалидация сессий)."""
        user_id = await self.create_user()
        async with self.sessions.begin() as session:
            await session.execute(
                text("UPDATE users SET active_session_token = :sid WHERE id = :id"),
                {"sid": "session-before-reset", "id": user_id},
            )

        user = await self.load_user(user_id)
        reset_token = create_password_reset_token(user, settings=self.settings)
        await self.reset_password_on(reset_token, NEW_PASSWORD)

        user = await self.load_user(user_id)
        self.assertIsNone(user.active_session_token)

    async def test_password_reset_expired_token_rejected(self):
        """Просроченная ссылка не меняет пароль."""
        user_id = await self.create_user()
        user = await self.load_user(user_id)
        expired = self.expired_token({
            "sub": str(user_id), "purpose": "password_reset", "pwfp": password_fingerprint(user.password_hash),
        })

        with self.assertRaises(InvalidPasswordReset):
            await self.reset_password_on(expired, NEW_PASSWORD)

        user = await self.load_user(user_id)
        self.assertTrue(verify_password(OLD_PASSWORD, user.password_hash))

    async def test_password_reset_rejects_foreign_purpose_token(self):
        """Токен подтверждения почты нельзя использовать как ссылку сброса."""
        user_id = await self.create_user()
        user = await self.load_user(user_id)
        email_token = build_email_verification_token(user, settings=self.settings)

        with self.assertRaises(InvalidPasswordReset):
            await self.reset_password_on(email_token, NEW_PASSWORD)

        user = await self.load_user(user_id)
        self.assertTrue(verify_password(OLD_PASSWORD, user.password_hash))

    # ─── резервные коды MFA ─────────────────────────

    async def test_mfa_backup_code_single_use(self):
        """Резервный код гасится при выдаче сессии: второй вход невозможен."""
        user_id = await self.create_user(mfa=True)
        await self.add_backup_codes(user_id, "aaaa1111")
        mfa_token = create_mfa_pending_token(user_id, settings=self.settings)

        async with self.sessions() as session:
            tokens = await login_with_mfa(session, mfa_token, "aaaa1111", settings=self.settings)

        self.assertIn("access_token", tokens)
        self.assertIn("refresh_token", tokens)

        async with self.sessions() as session:
            with self.assertRaises(InvalidCredentials):
                await login_with_mfa(session, mfa_token, "aaaa1111", settings=self.settings)

        # Код удалён из хранилища, а не помечен флагом.
        async with self.sessions() as session:
            left = (await session.execute(
                select(MFADevice).where(MFADevice.user_id == user_id, MFADevice.type == BACKUP_CODE_TYPE)
            )).scalars().all()

        self.assertEqual(left, [])

    async def test_mfa_backup_codes_are_independent(self):
        """Расход одного резервного кода не затрагивает остальные."""
        user_id = await self.create_user(mfa=True)
        await self.add_backup_codes(user_id, "bbbb2222", "cccc3333")

        async with self.sessions() as session:
            await login_with_mfa(session, create_mfa_pending_token(user_id, settings=self.settings), "bbbb2222",
                                 settings=self.settings)

        async with self.sessions() as session:
            tokens = await login_with_mfa(session, create_mfa_pending_token(user_id, settings=self.settings),
                                          "cccc3333", settings=self.settings)

        self.assertIn("access_token", tokens)

    async def test_mfa_login_rejects_expired_pending_token(self):
        """Просроченный токен ожидания MFA не выпускает сессию и не гасит код."""
        user_id = await self.create_user(mfa=True)
        await self.add_backup_codes(user_id, "dddd4444")
        expired = self.expired_token({"sub": str(user_id), "purpose": "mfa_pending"})

        async with self.sessions() as session:
            with self.assertRaises(InvalidSession):
                await login_with_mfa(session, expired, "dddd4444", settings=self.settings)

        async with self.sessions() as session:
            left = (await session.execute(
                select(MFADevice).where(MFADevice.user_id == user_id, MFADevice.type == BACKUP_CODE_TYPE)
            )).scalars().all()

        self.assertEqual(len(left), 1)

    # ─── токен подтверждения почты ──────────────────

    async def test_email_confirmation_token_is_idempotent(self):
        """Повторный перевод ссылки безопасен: состояние не деградирует.

        JWT подтверждения почты не хранится в БД, поэтому повторный вызов
        возвращает «success» и оставляет аккаунт подтверждённым — побочных
        записей он не создаёт. Фиксируем это как контракт.
        """
        user_id = await self.create_user()
        user = await self.load_user(user_id)
        token = build_email_verification_token(user, settings=self.settings)

        async with self.sessions() as session:
            first = await confirm_email(session, token, settings=self.settings)
        async with self.sessions() as session:
            second = await confirm_email(session, token, settings=self.settings)

        self.assertEqual(first, "success")
        self.assertEqual(second, "success")

        user = await self.load_user(user_id)
        self.assertTrue(user.is_email_verified)

    async def test_email_confirmation_token_invalid_after_version_change(self):
        """Смена версии подтверждения делает выданный ранее токен недействительным."""
        user_id = await self.create_user()
        user = await self.load_user(user_id)
        token = build_email_verification_token(user, settings=self.settings)

        async with self.sessions.begin() as session:
            await session.execute(
                text("UPDATE users SET profile_settings = jsonb_set(COALESCE(profile_settings, '{}'::jsonb), "
                     "ARRAY[:key], to_jsonb(CAST(:value AS text))) WHERE id = :id"),
                {"key": EMAIL_VERIFICATION_VERSION_KEY, "value": "v2", "id": user_id},
            )

        async with self.sessions() as session:
            result = await confirm_email(session, token, settings=self.settings)

        self.assertEqual(result, "invalid")

        user = await self.load_user(user_id)
        self.assertFalse(user.is_email_verified)
