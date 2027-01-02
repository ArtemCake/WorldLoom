# backend/app/modules/auth/oauth/providers.py

"""Реестр внешних провайдеров OAuth 2.0 и нормализация их профилей.

Каждый провайдер описывается спецификацией: адреса authorize/token/userinfo,
наборы scope и функция разбора профиля. Настройки client_id/client_secret
читаются из WebAppSettings по именам атрибутов, указанным в спецификации.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Callable

from backend.app.core.settings import WebAppSettings
from backend.app.modules.auth.errors import OAuthProfileError


@dataclass(frozen=True)
class ExternalProfile:
	"""Нормализованные данные профиля внешнего провайдера."""

	external_id: str
	email: str
	email_verified: bool
	nickname: str | None
	avatar_url: str | None


@dataclass(frozen=True)
class OAuthProviderSpec:
	"""Параметры подключения одного провайдера OAuth 2.0."""

	id: str
	display_name: str
	authorize_url: str
	token_url: str
	userinfo_url: str
	scopes: tuple[str, ...]
	client_id_attr: str
	client_secret_attr: str
	parse_profile: Callable[[dict[str, Any]], ExternalProfile]
	# Схема заголовка Authorization для запроса профиля: Яндекс принимает
	# legacy-схему OAuth, остальные провайдеры — стандартную Bearer.
	userinfo_auth_scheme: str = "Bearer"


def _require(mapping: dict[str, Any], key: str, message: str) -> Any:
	"""Вернуть значение поля профиля или выбросить понятную ошибку."""
	value = mapping.get(key)
	if value is None or (isinstance(value, str) and not value.strip()):
		raise OAuthProfileError(message)
	return value


def _optional_str(mapping: dict[str, Any], key: str) -> str | None:
	"""Вернуть непустую строку или None."""
	value = mapping.get(key)
	if isinstance(value, str) and value.strip():
		return value.strip()
	return None


def _parse_google(profile: dict[str, Any]) -> ExternalProfile:
	"""Разобрать профиль Google (OpenID Connect)."""
	external_id = str(_require(profile, "sub", "Google не вернул идентификатор пользователя."))
	email = str(_require(profile, "email", "Google не вернул email."))
	verified = bool(profile.get("email_verified", False))
	return ExternalProfile(
		external_id=external_id,
		email=email,
		email_verified=verified,
		nickname=_optional_str(profile, "name") or _optional_str(profile, "given_name"),
		avatar_url=_optional_str(profile, "picture"),
	)


def _parse_discord(profile: dict[str, Any]) -> ExternalProfile:
	"""Разобрать профиль Discord."""
	external_id = str(_require(profile, "id", "Discord не вернул идентификатор пользователя."))
	email = str(_require(profile, "email", "Discord не вернул email."))
	verified = bool(profile.get("verified", False))
	nickname = _optional_str(profile, "global_name") or _optional_str(profile, "username")
	return ExternalProfile(
		external_id=external_id,
		email=email,
		email_verified=verified,
		nickname=nickname,
		avatar_url=_optional_str(profile, "avatar"),
	)


def _parse_yandex(profile: dict[str, Any]) -> ExternalProfile:
	"""Разобрать профиль Яндекс ID.

	Яндекс не передаёт отдельный флаг подтверждения email: адрес
	default_email считается подтверждённым, если передан.
	"""
	external_id = str(_require(profile, "id", "Яндекс не вернул идентификатор пользователя."))
	email = str(_require(profile, "default_email", "Яндекс не вернул email."))
	nickname = _optional_str(profile, "real_name") or _optional_str(profile, "display_name")
	return ExternalProfile(
		external_id=external_id,
		email=email,
		email_verified=True,
		nickname=nickname,
		avatar_url=None,
	)


# Порядок определяет порядок вывода кнопок на страницах входа.
PROVIDERS: tuple[OAuthProviderSpec, ...] = (
	OAuthProviderSpec(
		id="google",
		display_name="Google",
		authorize_url="https://accounts.google.com/o/oauth2/v2/auth",
		token_url="https://oauth2.googleapis.com/token",
		userinfo_url="https://openidconnect.googleapis.com/v1/userinfo",
		scopes=("openid", "email", "profile"),
		client_id_attr="OAUTH_GOOGLE_CLIENT_ID",
		client_secret_attr="OAUTH_GOOGLE_CLIENT_SECRET",
		parse_profile=_parse_google,
	),
	OAuthProviderSpec(
		id="discord",
		display_name="Discord",
		authorize_url="https://discord.com/oauth2/authorize",
		token_url="https://discord.com/api/oauth2/token",
		userinfo_url="https://discord.com/api/users/@me",
		scopes=("identify", "email"),
		client_id_attr="OAUTH_DISCORD_CLIENT_ID",
		client_secret_attr="OAUTH_DISCORD_CLIENT_SECRET",
		parse_profile=_parse_discord,
	),
	OAuthProviderSpec(
		id="yandex",
		display_name="Яндекс ID",
		authorize_url="https://oauth.yandex.ru/authorize",
		token_url="https://oauth.yandex.ru/token",
		userinfo_url="https://login.yandex.ru/info?format=json",
		scopes=(),
		client_id_attr="OAUTH_YANDEX_CLIENT_ID",
		client_secret_attr="OAUTH_YANDEX_CLIENT_SECRET",
		parse_profile=_parse_yandex,
	),
)

_PROVIDERS_BY_ID: dict[str, OAuthProviderSpec] = {spec.id: spec for spec in PROVIDERS}


def get_provider(provider_id: str) -> OAuthProviderSpec | None:
	"""Найти спецификацию провайдера по идентификатору."""
	return _PROVIDERS_BY_ID.get(provider_id)


def provider_credentials(spec: OAuthProviderSpec, settings: WebAppSettings) -> tuple[str, str] | None:
	"""Вернуть пару (client_id, client_secret) или None, если провайдер не настроен."""
	client_id = getattr(settings, spec.client_id_attr, None)
	client_secret = getattr(settings, spec.client_secret_attr, None)
	if not client_id or not client_secret:
		return None
	return str(client_id), str(client_secret)


def enabled_providers(settings: WebAppSettings) -> list[OAuthProviderSpec]:
	"""Список настроенных провайдеров в порядке вывода на страницу."""
	return [spec for spec in PROVIDERS if provider_credentials(spec, settings) is not None]