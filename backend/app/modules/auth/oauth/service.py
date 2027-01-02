# backend/app/modules/auth/oauth/service.py

"""Сценарии входа через внешнего провайдера OAuth 2.0.

Модуль не создаёт HTTP-клиент сам: клиент передаётся вызывающей стороной,
чтобы тесты подменяли сетевые ответы. Все прикладные отказы — подклассы
OAuthError из errors.py.
"""

from __future__ import annotations

import re
import secrets
from dataclasses import dataclass
from datetime import datetime, timezone
from urllib.parse import urlencode
from uuid import uuid4

import httpx
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import lazyload

from backend.app.core.crypto import hash_email
from backend.app.core.settings import WebAppSettings
from backend.app.modules.auth.errors import (
	OAuthAccountConflict,
	OAuthAccountUnavailable,
	OAuthError,
	OAuthLinkConflict,
	OAuthProfileError,
	OAuthProviderError,
)
from backend.app.modules.auth.models.oauth import OAuthProvider
from backend.app.modules.auth.oauth.providers import (
	ExternalProfile,
	OAuthProviderSpec,
	enabled_providers,
	get_provider,
	provider_credentials,
)
from backend.app.modules.auth.services.authentication import issue_login_session
from backend.app.modules.auth.services.tokens import (
	InvalidToken,
	create_oauth_state_token,
	decode_oauth_state_token,
)
from backend.app.modules.users.enums import SystemRole
from backend.app.modules.users.models.user import User

# Никнейм в БД ограничен ^[\w\-]+$ и длиной 3..32 символа.
_NICKNAME_INVALID = re.compile(r"[^\w\-]")
_NICKNAME_MIN_LENGTH = 3
_NICKNAME_MAX_LENGTH = 32
_NICKNAME_FALLBACK = "player"

OAUTH_STATE_SESSION_KEY = "oauth_state"


@dataclass(frozen=True)
class OAuthLoginOutcome:
	"""Итог успешного входа через провайдера."""

	user: User
	tokens: dict[str, str]
	created_account: bool


def sanitize_nickname(raw: str | None) -> str:
	"""Очистить имя из профиля до допустимых символов никнейма.

	Недопустимые символы удаляются, краевые дефисы и подчёркивания
	обрезаются, чтобы полученный никнейм не начинался и не заканчивался разделителем.
	"""
	cleaned = _NICKNAME_INVALID.sub("", (raw or "").strip())
	return cleaned.strip("_-")


async def _unique_nickname(session: AsyncSession, base: str) -> str:
	"""Подобрать свободный никнейм, добавив числовой суффикс при занятости."""
	base = (base if len(base) >= _NICKNAME_MIN_LENGTH else _NICKNAME_FALLBACK)[:_NICKNAME_MAX_LENGTH]

	candidate = base
	suffix = 1
	while await session.scalar(select(User.id).where(User.nickname == candidate)) is not None:
		suffix += 1
		tail = f"_{suffix}"
		candidate = base[: _NICKNAME_MAX_LENGTH - len(tail)] + tail

	return candidate


def create_state_token(provider_id: str, nonce: str, *, settings: WebAppSettings) -> str:
	"""Создать подписанный параметр state для запуска входа у провайдера."""
	return create_oauth_state_token(provider_id, nonce, settings=settings)


def new_state_nonce() -> str:
	"""Случайный nonce для привязки state к текущей браузерной сессии."""
	return secrets.token_urlsafe(24)


def validate_state_token(token: str, provider_id: str, session_nonce: str | None, *, settings: WebAppSettings) -> None:
	"""Сверить state из callback с провайдером и nonce в браузерной сессии.

	Бросает OAuthProviderError, если токен невалиден, относится к другому
	провайдеру или nonce не совпадает (защита от CSRF и подмены потока).
	"""
	if not session_nonce:
		raise OAuthProviderError("Сессия входа не найдена. Начните вход заново.")

	try:
		payload = decode_oauth_state_token(token, secret_key=settings.SECRET_KEY, algorithm=settings.ALGORITHM)
	except InvalidToken:
		raise OAuthProviderError("Недействительный параметр state. Начните вход заново.") from None

	if payload.get("provider") != provider_id:
		raise OAuthProviderError("Параметр state не соответствует провайдеру.")

	if not secrets.compare_digest(str(payload.get("nonce", "")), session_nonce):
		raise OAuthProviderError("Параметр state не совпадает с сессией браузера.")


def build_authorize_url(spec: OAuthProviderSpec, client_id: str, state: str, redirect_uri: str) -> str:
	"""Собрать URL перехода к экрану согласия провайдера."""
	params = {
		"response_type": "code",
		"client_id": client_id,
		"redirect_uri": redirect_uri,
		"state": state,
	}
	if spec.scopes:
		params["scope"] = " ".join(spec.scopes)

	return f"{spec.authorize_url}?{urlencode(params)}"


async def exchange_code_for_token(
	spec: OAuthProviderSpec,
	code: str,
	client_id: str,
	client_secret: str,
	redirect_uri: str,
	client: httpx.AsyncClient,
) -> str:
	"""Обменять код авторизации на access-токен провайдера."""
	response = await client.post(
		spec.token_url,
		data={
			"grant_type": "authorization_code",
			"code": code,
			"redirect_uri": redirect_uri,
			"client_id": client_id,
			"client_secret": client_secret,
		},
		headers={"Accept": "application/json"},
	)

	if response.status_code != 200:
		raise OAuthProviderError(f"Провайдер отклонил обмен кода ({response.status_code}).")

	try:
		payload = response.json()
	except ValueError:
		raise OAuthProviderError("Провайдер вернул некорректный ответ на обмен кода.") from None

	access_token = payload.get("access_token") if isinstance(payload, dict) else None
	if not access_token or not str(access_token).strip():
		raise OAuthProviderError("Провайдер не вернул access-токен.")

	return str(access_token)


async def fetch_profile(spec: OAuthProviderSpec, access_token: str, client: httpx.AsyncClient) -> ExternalProfile:
	"""Загрузить и нормализовать профиль пользователя у провайдера."""
	response = await client.get(
		spec.userinfo_url,
		headers={
			"Authorization": f"{spec.userinfo_auth_scheme} {access_token}",
			"Accept": "application/json",
		},
	)

	if response.status_code != 200:
		raise OAuthProviderError(f"Провайдер не вернул профиль ({response.status_code}).")

	try:
		data = response.json()
	except ValueError:
		raise OAuthProviderError("Провайдер вернул некорректный профиль.") from None

	if not isinstance(data, dict):
		raise OAuthProfileError("Провайдер вернул профиль в неожиданном формате.")

	return spec.parse_profile(data)


async def _find_link(session: AsyncSession, spec: OAuthProviderSpec, external_id: str) -> OAuthProvider | None:
	return await session.scalar(
		select(OAuthProvider).where(
			OAuthProvider.provider == spec.id,
			OAuthProvider.external_id == external_id,
		)
	)


async def _load_user_for_update(session: AsyncSession, user_id) -> User | None:
	return await session.scalar(
		select(User).where(User.id == user_id).options(lazyload("*")).with_for_update()
	)


async def _resolve_user(session: AsyncSession, spec: OAuthProviderSpec, profile: ExternalProfile) -> tuple[User, bool]:
	"""Найти пользователя по связи провайдера либо создать/привязать аккаунт.

	Возвращает пару (пользователь, признак созданного аккаунта).
	"""
	link = await _find_link(session, spec, profile.external_id)
	if link is not None:
		user = await _load_user_for_update(session, link.user_id)
		if user is None or not user.is_active:
			raise OAuthAccountUnavailable()
		return user, False

	# Связи нет: ищем аккаунт по email.
	existing = await session.scalar(
		select(User).where(User.email_hash == hash_email(profile.email)).options(lazyload("*")).with_for_update()
	)

	if existing is not None:
		# Автопривязка возможна только к подтверждённому провайдером email.
		if not profile.email_verified:
			raise OAuthAccountConflict()

		session.add(
			OAuthProvider(user_id=existing.id, provider=spec.id, external_id=profile.external_id)
		)
		if not existing.is_email_verified:
			existing.is_email_verified = True
		await session.commit()
		return existing, False

	# Новый аккаунт: email ещё не занят, создаём пользователя и связь.
	# Переход по кнопке провайдера считается принятием условий, как при регистрации.
	user = User(
		id=uuid4(),
		nickname=await _unique_nickname(session, sanitize_nickname(profile.nickname)),
		password_hash=None,
		is_active=True,
		is_email_verified=profile.email_verified,
		is_2fa_enabled=False,
		roles=[SystemRole.PLAYER],
		profile_settings={
			"terms_accepted_at": datetime.now(timezone.utc).isoformat(),
			"terms_version": "1.0",
			"created_via_oauth": spec.id,
		},
	)
	user.email = profile.email
	if profile.avatar_url:
		user.avatar_url = profile.avatar_url[:500]

	session.add(user)
	session.add(OAuthProvider(user_id=user.id, provider=spec.id, external_id=profile.external_id))

	try:
		await session.commit()
	except IntegrityError:
		# Параллельный запрос мог занять email или никнейм между проверкой и записью.
		await session.rollback()
		raise OAuthProviderError("Не удалось создать аккаунт: данные уже заняты. Войдите по паролю.") from None

	return user, True


async def complete_oauth_login(
	session: AsyncSession,
	provider_id: str,
	code: str,
	redirect_uri: str,
	*,
	settings: WebAppSettings,
	client: httpx.AsyncClient,
) -> OAuthLoginOutcome:
	"""Полный сценарий: обмен кода, профиль, резолв пользователя, выдача сессии."""
	spec = get_provider(provider_id)
	if spec is None:
		raise OAuthError("Неизвестный провайдер авторизации.")

	credentials = provider_credentials(spec, settings)
	if credentials is None:
		raise OAuthProviderError("Провайдер не настроен на сервере.")

	client_id, client_secret = credentials

	access_token = await exchange_code_for_token(spec, code, client_id, client_secret, redirect_uri, client)
	profile = await fetch_profile(spec, access_token, client)

	user, created = await _resolve_user(session, spec, profile)

	tokens = await issue_login_session(session, user, settings=settings)
	await session.commit()

	return OAuthLoginOutcome(user=user, tokens=tokens, created_account=created)


async def unlink_provider(session: AsyncSession, user: User, provider_id: str) -> None:
	"""Отвязать провайдера, запретив удаление единственного способа входа."""
	spec = get_provider(provider_id)
	if spec is None:
		raise OAuthError("Неизвестный провайдер авторизации.")

	link = await session.scalar(
		select(OAuthProvider).where(
			OAuthProvider.user_id == user.id,
			OAuthProvider.provider == provider_id,
		)
	)
	if link is None:
		raise OAuthError("Провайдер не привязан к аккаунту.")

	remaining = await session.scalar(
		select(OAuthProvider.id).where(
			OAuthProvider.user_id == user.id,
			OAuthProvider.id != link.id,
		)
	)

	# Пароль или другой провайдер обязаны остаться, иначе вход станет невозможен.
	if not user.password_hash and remaining is None:
		raise OAuthLinkConflict()

	await session.delete(link)
	await session.commit()


def provider_list_for_page(settings: WebAppSettings) -> list[dict[str, str]]:
	"""Список настроенных провайдеров для шаблонов: id и отображаемое имя."""
	return [{"id": spec.id, "name": spec.display_name} for spec in enabled_providers(settings)]