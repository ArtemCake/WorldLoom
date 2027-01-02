# tests/python/auth/test_oauth.py

"""Внешняя авторизация OAuth 2.0: state, разбор профилей, привязка аккаунтов.

Проверяются:
1. Подписанный параметр state: срок, провайдер, nonce браузерной сессии.
2. Нормализация профилей Google/Discord/Яндекс и отказ при нехватке данных.
3. Активность провайдера по наличию client_id и client_secret.
4. Обмен кода на токен и загрузка профиля через подменяемый HTTP-клиент.
5. Резолв пользователя: создание, существующая связь, автопривязка по
   подтверждённому email, конфликт по неподтверждённому email, уникальный ник.
6. Отвязка провайдера с защитой единственного способа входа.
"""

from __future__ import annotations

import os
import unittest
from datetime import datetime, timedelta, timezone
from uuid import UUID, uuid4

import httpx
from jose import jwt
from sqlalchemy import select, text
from sqlalchemy.engine import make_url
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.pool import NullPool

from backend.app.infrastructure.database.model_registry import configure_models

configure_models()

from backend.app.core.settings import WebAppSettings
from backend.app.modules.auth.errors import (
	OAuthAccountConflict,
	OAuthError,
	OAuthLinkConflict,
	OAuthProfileError,
	OAuthProviderError,
)
from backend.app.modules.auth.models.oauth import OAuthProvider
from backend.app.modules.auth.oauth.providers import (
	get_provider,
	enabled_providers,
	provider_credentials,
)
from backend.app.modules.auth.oauth.service import (
	build_authorize_url,
	complete_oauth_login,
	create_state_token,
	fetch_profile,
	exchange_code_for_token,
	new_state_nonce,
	sanitize_nickname,
	validate_state_token,
	unlink_provider,
)
from backend.app.modules.auth.services.tokens import InvalidToken, decode_oauth_state_token
from backend.app.modules.users.enums import SystemRole
from backend.app.modules.users.models.user import User
from tests.python.rules.pg_support import PostgresTestCase, apply_migrations, require_connection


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


def settings_with_google() -> WebAppSettings:
	"""Настройки с включённым Google-провайдером."""
	settings = WebAppSettings()
	settings.OAUTH_GOOGLE_CLIENT_ID = "test-google-id"
	settings.OAUTH_GOOGLE_CLIENT_SECRET = "test-google-secret"
	return settings


class StateTokenTests(unittest.TestCase):
	"""Подписанный параметр state и его сверка в callback."""

	def setUp(self):
		self.settings = WebAppSettings()

	def test_roundtrip(self):
		token = create_state_token("google", "nonce-1", settings=self.settings)
		payload = decode_oauth_state_token(token, secret_key=self.settings.SECRET_KEY, algorithm=self.settings.ALGORITHM)
		self.assertEqual(payload["provider"], "google")
		self.assertEqual(payload["nonce"], "nonce-1")
		self.assertEqual(payload["purpose"], "oauth_state")

	def test_validate_accepts_matching(self):
		nonce = new_state_nonce()
		token = create_state_token("google", nonce, settings=self.settings)
		validate_state_token(token, "google", nonce, settings=self.settings)

	def test_validate_rejects_missing_session_nonce(self):
		token = create_state_token("google", "n", settings=self.settings)
		with self.assertRaises(OAuthProviderError):
			validate_state_token(token, "google", None, settings=self.settings)

	def test_validate_rejects_wrong_provider(self):
		nonce = new_state_nonce()
		token = create_state_token("google", nonce, settings=self.settings)
		with self.assertRaises(OAuthProviderError):
			validate_state_token(token, "discord", nonce, settings=self.settings)

	def test_validate_rejects_nonce_mismatch(self):
		token = create_state_token("google", "expected", settings=self.settings)
		with self.assertRaises(OAuthProviderError):
			validate_state_token(token, "google", "different", settings=self.settings)

	def test_validate_rejects_tampered_token(self):
		token = create_state_token("google", "n", settings=self.settings)
		tampered = token[:-2] + ("ab" if not token.endswith("ab") else "cd")
		with self.assertRaises(OAuthProviderError):
			validate_state_token(tampered, "google", "n", settings=self.settings)

	def test_validate_rejects_expired(self):
		payload = {
			"sub": "oauth-state",
			"purpose": "oauth_state",
			"provider": "google",
			"nonce": "n",
			"exp": datetime.now(timezone.utc) - timedelta(minutes=5),
		}
		token = jwt.encode(payload, self.settings.SECRET_KEY, algorithm=self.settings.ALGORITHM)
		with self.assertRaises(OAuthProviderError):
			validate_state_token(token, "google", "n", settings=self.settings)

	def test_decode_rejects_foreign_purpose(self):
		payload = {"sub": "oauth-state", "purpose": "password_reset", "exp": datetime.now(timezone.utc) + timedelta(minutes=5)}
		token = jwt.encode(payload, self.settings.SECRET_KEY, algorithm=self.settings.ALGORITHM)
		with self.assertRaises(InvalidToken):
			decode_oauth_state_token(token, secret_key=self.settings.SECRET_KEY, algorithm=self.settings.ALGORITHM)


class ProviderRegistryTests(unittest.TestCase):
	"""Активность провайдеров и разбор их профилей."""

	def setUp(self):
		self.settings = WebAppSettings()

	def test_no_providers_by_default(self):
		self.assertEqual(enabled_providers(self.settings), [])

	def test_provider_enabled_with_both_credentials(self):
		self.settings.OAUTH_GOOGLE_CLIENT_ID = "id"
		self.assertIsNone(provider_credentials(get_provider("google"), self.settings))
		self.settings.OAUTH_GOOGLE_CLIENT_SECRET = "secret"
		self.assertIsNotNone(provider_credentials(get_provider("google"), self.settings))
		self.assertEqual([spec.id for spec in enabled_providers(self.settings)], ["google"])

	def test_unknown_provider(self):
		self.assertIsNone(get_provider("nonexistent"))

	def test_build_authorize_url_includes_params(self):
		spec = get_provider("google")
		url = build_authorize_url(spec, "cid", "state-1", "https://app/cb")
		self.assertTrue(url.startswith(spec.authorize_url))
		self.assertIn("client_id=cid", url)
		self.assertIn("state=state-1", url)
		self.assertIn("response_type=code", url)
		self.assertIn("scope=openid", url)

	def test_sanitize_nickname(self):
		self.assertEqual(sanitize_nickname("John Doe"), "JohnDoe")
		self.assertEqual(sanitize_nickname("  Аня-  "), "Аня")
		self.assertEqual(sanitize_nickname(None), "")
		self.assertEqual(sanitize_nickname("!!!"), "")

	def test_parse_google(self):
		profile = get_provider("google").parse_profile(
			{"sub": "g1", "email": "a@b.com", "email_verified": True, "name": "A", "picture": "http://p.png"}
		)
		self.assertEqual(profile.external_id, "g1")
		self.assertEqual(profile.email, "a@b.com")
		self.assertTrue(profile.email_verified)
		self.assertEqual(profile.nickname, "A")

	def test_parse_google_missing_email(self):
		with self.assertRaises(OAuthProfileError):
			get_provider("google").parse_profile({"sub": "g1"})

	def test_parse_discord(self):
		profile = get_provider("discord").parse_profile(
			{"id": "d1", "email": "c@d.com", "verified": True, "global_name": "C", "username": "cuser"}
		)
		self.assertEqual(profile.external_id, "d1")
		self.assertEqual(profile.nickname, "C")

	def test_parse_yandex(self):
		profile = get_provider("yandex").parse_profile(
			{"id": "y1", "default_email": "e@yandex.ru", "real_name": "E", "display_name": "edisplay"}
		)
		self.assertEqual(profile.external_id, "y1")
		self.assertTrue(profile.email_verified)
		self.assertEqual(profile.nickname, "E")

	def test_parse_yandex_missing_email(self):
		with self.assertRaises(OAuthProfileError):
			get_provider("yandex").parse_profile({"id": "y1"})


class ProviderHttpTests(unittest.IsolatedAsyncioTestCase):
	"""Обмен кода и загрузка профиля через подменяемый транспорт."""

	def setUp(self):
		self.spec = get_provider("google")

	async def test_exchange_code_success(self):
		from urllib.parse import parse_qsl

		def handler(request: httpx.Request) -> httpx.Response:
			self.assertEqual(request.url.path, "/token")
			body = dict(parse_qsl(request.content.decode()))
			self.assertEqual(body["grant_type"], "authorization_code")
			self.assertEqual(body["code"], "the-code")
			return httpx.Response(200, json={"access_token": "at-1", "token_type": "Bearer"})

		async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
			token = await exchange_code_for_token(self.spec, "the-code", "cid", "csecret", "https://app/cb", client)

		self.assertEqual(token, "at-1")

	async def test_exchange_code_rejects_error_status(self):
		def handler(request: httpx.Request) -> httpx.Response:
			return httpx.Response(400, json={"error": "invalid_grant"})

		async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
			with self.assertRaises(OAuthProviderError):
				await exchange_code_for_token(self.spec, "bad", "cid", "csecret", "https://app/cb", client)

	async def test_exchange_code_rejects_missing_token(self):
		def handler(request: httpx.Request) -> httpx.Response:
			return httpx.Response(200, json={"token_type": "Bearer"})

		async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
			with self.assertRaises(OAuthProviderError):
				await exchange_code_for_token(self.spec, "c", "cid", "csecret", "https://app/cb", client)

	async def test_fetch_profile_success(self):
		def handler(request: httpx.Request) -> httpx.Response:
			self.assertEqual(request.headers.get("Authorization"), "Bearer at-1")
			return httpx.Response(200, json={"sub": "g1", "email": "a@b.com", "email_verified": True, "name": "A"})

		async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
			profile = await fetch_profile(self.spec, "at-1", client)

		self.assertEqual(profile.external_id, "g1")

	async def test_fetch_profile_rejects_error_status(self):
		def handler(request: httpx.Request) -> httpx.Response:
			return httpx.Response(500)

		async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
			with self.assertRaises(OAuthProviderError):
				await fetch_profile(self.spec, "at-1", client)


class OAuthUserResolutionTests(PostgresTestCase):
	"""Резолв пользователя и полный сценарий входа через провайдера."""

	async def asyncSetUp(self):
		url = database_url()
		await require_connection(url)

		self.settings = settings_with_google()
		self.schema = f"wl_oauth_{uuid4().hex}"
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

	async def create_orm_user(self, *, email: str, nickname: str, password_hash: str | None = None,
			email_verified: bool = False, is_active: bool = True) -> UUID:
		"""Создать пользователя через ORM, чтобы email захешировался штатно."""
		user_id = uuid4()
		async with self.sessions.begin() as session:
			user = User(
				id=user_id, nickname=nickname, password_hash=password_hash, is_active=is_active,
				is_email_verified=email_verified, is_2fa_enabled=False, roles=[SystemRole.PLAYER],
			)
			user.email = email
			session.add(user)
		return user_id

	async def load_user(self, user_id: UUID) -> User | None:
		async with self.sessions() as session:
			return await session.get(User, user_id)

	async def count_links(self, user_id: UUID, provider: str | None = None) -> int:
		async with self.sessions() as session:
			query = select(OAuthProvider.id).where(OAuthProvider.user_id == user_id)
			if provider is not None:
				query = query.where(OAuthProvider.provider == provider)
			return len((await session.scalars(query)).all())

	# ─── резолв пользователя ─────────────────────────

	async def test_resolve_creates_new_user(self):
		from backend.app.modules.auth.oauth.providers import ExternalProfile
		from backend.app.modules.auth.oauth.service import _resolve_user

		profile = ExternalProfile(external_id="g-new", email="new@example.com", email_verified=True, nickname="New Hero", avatar_url=None)

		async with self.sessions() as session:
			user, created = await _resolve_user(session, get_provider("google"), profile)

		self.assertTrue(created)
		self.assertIsNone(user.password_hash)
		self.assertTrue(user.is_email_verified)
		self.assertEqual(user.nickname, "NewHero")
		self.assertEqual(await self.count_links(user.id, "google"), 1)

	async def test_resolve_existing_link_returns_same_user(self):
		from backend.app.modules.auth.oauth.providers import ExternalProfile
		from backend.app.modules.auth.oauth.service import _resolve_user

		profile = ExternalProfile(external_id="g-dup", email="dup@example.com", email_verified=True, nickname="Dup", avatar_url=None)

		async with self.sessions() as session:
			first, first_created = await _resolve_user(session, get_provider("google"), profile)
		async with self.sessions() as session:
			second, second_created = await _resolve_user(session, get_provider("google"), profile)

		self.assertTrue(first_created)
		self.assertFalse(second_created)
		self.assertEqual(first.id, second.id)
		self.assertEqual(await self.count_links(first.id, "google"), 1)

	async def test_resolve_links_verified_email_to_existing_account(self):
		from backend.app.modules.auth.oauth.providers import ExternalProfile
		from backend.app.modules.auth.oauth.service import _resolve_user

		existing_id = await self.create_orm_user(email="linked@example.com", nickname="linkeduser", password_hash="hash")
		profile = ExternalProfile(external_id="g-link", email="linked@example.com", email_verified=True, nickname="Linked", avatar_url=None)

		async with self.sessions() as session:
			user, created = await _resolve_user(session, get_provider("google"), profile)

		self.assertFalse(created)
		self.assertEqual(user.id, existing_id)
		self.assertEqual(await self.count_links(existing_id, "google"), 1)

	async def test_resolve_rejects_unverified_email_match(self):
		from backend.app.modules.auth.oauth.providers import ExternalProfile
		from backend.app.modules.auth.oauth.service import _resolve_user

		await self.create_orm_user(email="taken@example.com", nickname="takenuser", password_hash="hash")
		profile = ExternalProfile(external_id="g-x", email="taken@example.com", email_verified=False, nickname="X", avatar_url=None)

		async with self.sessions() as session:
			with self.assertRaises(OAuthAccountConflict):
				await _resolve_user(session, get_provider("google"), profile)

	async def test_resolve_adds_unique_nickname_suffix(self):
		from backend.app.modules.auth.oauth.providers import ExternalProfile
		from backend.app.modules.auth.oauth.service import _resolve_user

		await self.create_orm_user(email="first@example.com", nickname="hero", password_hash="hash")
		profile = ExternalProfile(external_id="g-y", email="second@example.com", email_verified=True, nickname="hero", avatar_url=None)

		async with self.sessions() as session:
			user, created = await _resolve_user(session, get_provider("google"), profile)

		self.assertTrue(created)
		self.assertEqual(user.nickname, "hero_2")

	async def test_resolve_rejects_inactive_linked_user(self):
		from backend.app.modules.auth.oauth.providers import ExternalProfile
		from backend.app.modules.auth.oauth.service import _resolve_user

		user_id = await self.create_orm_user(email="inactive@example.com", nickname="inactiveuser", password_hash="hash", is_active=False)
		async with self.sessions.begin() as session:
			session.add(OAuthProvider(user_id=user_id, provider="google", external_id="g-inactive"))

		profile = ExternalProfile(external_id="g-inactive", email="inactive@example.com", email_verified=True, nickname="I", avatar_url=None)

		async with self.sessions() as session:
			with self.assertRaises(OAuthError):
				await _resolve_user(session, get_provider("google"), profile)

	# ─── полный сценарий входа ───────────────────────

	async def test_complete_oauth_login_creates_account_and_tokens(self):
		def handler(request: httpx.Request) -> httpx.Response:
			if request.url.path.endswith("/token"):
				return httpx.Response(200, json={"access_token": "at-full", "token_type": "Bearer"})
			return httpx.Response(200, json={
				"sub": "g-full", "email": "full@example.com", "email_verified": True, "name": "Full Hero",
			})

		async with self.sessions() as session:
			async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
				outcome = await complete_oauth_login(
					session, "google", "code-1", "https://app/cb", settings=self.settings, client=client,
				)

		self.assertTrue(outcome.created_account)
		self.assertIn("access_token", outcome.tokens)
		self.assertIn("refresh_token", outcome.tokens)

		user = await self.load_user(outcome.user.id)
		self.assertIsNotNone(user)
		self.assertIsNotNone(user.active_session_token)
		self.assertEqual(await self.count_links(outcome.user.id, "google"), 1)

	async def test_complete_oauth_login_rejects_unconfigured_provider(self):
		bare = WebAppSettings()
		async with self.sessions() as session:
			async with httpx.AsyncClient(transport=httpx.MockTransport(lambda request: httpx.Response(200, json={}))) as client:
				with self.assertRaises(OAuthProviderError):
					await complete_oauth_login(session, "google", "code", "https://app/cb", settings=bare, client=client)

	async def test_complete_oauth_login_rejects_unknown_provider(self):
		async with self.sessions() as session:
			async with httpx.AsyncClient(transport=httpx.MockTransport(lambda request: httpx.Response(200, json={}))) as client:
				with self.assertRaises(OAuthError):
					await complete_oauth_login(session, "nonexistent", "code", "https://app/cb", settings=self.settings, client=client)

	# ─── отвязка провайдера ──────────────────────────

	async def test_unlink_with_password_ok(self):
		user_id = await self.create_orm_user(email="u-pw@example.com", nickname="pwuser", password_hash="hash")
		async with self.sessions.begin() as session:
			session.add(OAuthProvider(user_id=user_id, provider="google", external_id="g-u1"))

		user = await self.load_user(user_id)
		async with self.sessions() as session:
			await unlink_provider(session, user, "google")

		self.assertEqual(await self.count_links(user_id, "google"), 0)

	async def test_unlink_last_method_without_password_conflicts(self):
		user_id = await self.create_orm_user(email="u-only@example.com", nickname="onlyuser", password_hash=None)
		async with self.sessions.begin() as session:
			session.add(OAuthProvider(user_id=user_id, provider="google", external_id="g-u2"))

		user = await self.load_user(user_id)
		async with self.sessions() as session:
			with self.assertRaises(OAuthLinkConflict):
				await unlink_provider(session, user, "google")

		self.assertEqual(await self.count_links(user_id, "google"), 1)

	async def test_unlink_one_of_two_providers_ok(self):
		user_id = await self.create_orm_user(email="u-two@example.com", nickname="twouser", password_hash=None)
		async with self.sessions.begin() as session:
			session.add(OAuthProvider(user_id=user_id, provider="google", external_id="g-a"))
			session.add(OAuthProvider(user_id=user_id, provider="discord", external_id="d-a"))

		user = await self.load_user(user_id)
		async with self.sessions() as session:
			await unlink_provider(session, user, "google")

		self.assertEqual(await self.count_links(user_id, "google"), 0)
		self.assertEqual(await self.count_links(user_id, "discord"), 1)

	async def test_unlink_missing_link_raises(self):
		user_id = await self.create_orm_user(email="u-none@example.com", nickname="noneuser", password_hash="hash")
		user = await self.load_user(user_id)
		async with self.sessions() as session:
			with self.assertRaises(OAuthError):
				await unlink_provider(session, user, "google")


if __name__ == "__main__":
	unittest.main()