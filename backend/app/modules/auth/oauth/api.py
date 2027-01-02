# backend/app/modules/auth/oauth/api.py

"""HTTP-маршруты входа через внешнего провайдера OAuth 2.0.

start и callback — браузерные переходы (GET), поэтому CSRF к ним не
применяется; защита потока обеспечивается параметром state. Отвязка
провайдера (DELETE) требует авторизации и CSRF-заголовка.
"""

from __future__ import annotations

from typing import Annotated

import httpx
from fastapi import APIRouter, Depends, Request
from sqlalchemy.ext.asyncio import AsyncSession
from starlette.responses import JSONResponse, RedirectResponse, Response

from backend.app.core.settings import WebAppSettings
from backend.app.infrastructure.database.session import get_async_session
from backend.app.modules.auth.cookies import set_auth_cookies
from backend.app.modules.auth.dependencies import get_current_user
from backend.app.modules.auth.errors import AuthError
from backend.app.modules.auth.http import AuthErrorRoute, get_auth_settings
from backend.app.modules.auth.oauth.providers import get_provider, provider_credentials
from backend.app.modules.auth.oauth.service import (
	OAUTH_STATE_SESSION_KEY,
	build_authorize_url,
	complete_oauth_login,
	create_state_token,
	new_state_nonce,
	provider_list_for_page,
	unlink_provider,
	validate_state_token,
)
from backend.app.modules.users.models.user import User
from backend.app.web.csrf import enforce_csrf

router = APIRouter(prefix="/auth/oauth", tags=["auth-oauth"], route_class=AuthErrorRoute)
mutations = APIRouter(route_class=AuthErrorRoute, dependencies=[Depends(enforce_csrf)])

AuthSession = Annotated[AsyncSession, Depends(get_async_session)]
AuthSettings = Annotated[WebAppSettings, Depends(get_auth_settings)]
CurrentUser = Annotated[User, Depends(get_current_user)]

# Внешние провайдеры могут отвечать медленно; ограничиваем ожидание.
_OAUTH_HTTP_TIMEOUT = httpx.Timeout(10.0, connect=5.0)


def _login_error_redirect(message: str) -> RedirectResponse:
	"""Вернуть пользователя на страницу входа с причиной отказа."""
	from urllib.parse import quote

	return RedirectResponse(url=f"/login?oauth_error={quote(message)}", status_code=303)


@router.get("/providers", name="oauth_providers_list")
async def list_oauth_providers(settings: AuthSettings) -> JSONResponse:
	"""Список настроенных провайдеров для отображения кнопок входа."""
	return JSONResponse(content={"providers": provider_list_for_page(settings)})


@router.get("/{provider_id}/start", name="oauth_start")
async def start_oauth_login(provider_id: str, request: Request, settings: AuthSettings) -> Response:
	"""Создать state, привязать его к браузерной сессии и перенаправить к провайдеру."""
	spec = get_provider(provider_id)
	if spec is None:
		return _login_error_redirect("Неизвестный провайдер авторизации.")

	credentials = provider_credentials(spec, settings)
	if credentials is None:
		return _login_error_redirect("Провайдер не настроен на сервере.")

	client_id, _ = credentials
	nonce = new_state_nonce()
	request.session[OAUTH_STATE_SESSION_KEY] = nonce

	state = create_state_token(provider_id, nonce, settings=settings)
	redirect_uri = str(request.url_for("oauth_callback", provider_id=provider_id))
	authorize_url = build_authorize_url(spec, client_id, state, redirect_uri)

	return RedirectResponse(url=authorize_url, status_code=302)


@router.get("/{provider_id}/callback", name="oauth_callback")
async def oauth_callback(provider_id: str, request: Request, session: AuthSession, settings: AuthSettings,
		code: str = "", state: str = "", error: str = "") -> Response:
	"""Принять код от провайдера, проверить state и завершить вход."""
	if error:
		return _login_error_redirect("Провайдер отклонил авторизацию.")

	spec = get_provider(provider_id)
	if spec is None or not code or not state:
		return _login_error_redirect("Некорректный ответ провайдера.")

	session_nonce = request.session.pop(OAUTH_STATE_SESSION_KEY, None)

	try:
		validate_state_token(state, provider_id, session_nonce, settings=settings)
	except AuthError as exc:
		await session.rollback()
		return _login_error_redirect(exc.message)

	try:
		async with httpx.AsyncClient(timeout=_OAUTH_HTTP_TIMEOUT) as client:
			outcome = await complete_oauth_login(
				session, provider_id, code, str(request.url_for("oauth_callback", provider_id=provider_id)),
				settings=settings, client=client,
			)
	except AuthError as exc:
		await session.rollback()
		return _login_error_redirect(exc.message)
	except httpx.HTTPError:
		await session.rollback()
		return _login_error_redirect("Провайдер недоступен. Попробуйте позже.")

	response = RedirectResponse(url="/profile", status_code=303)
	set_auth_cookies(response, outcome.tokens, settings=settings)
	return response


@mutations.delete("/{provider_id}", name="oauth_unlink")
async def unlink_oauth_provider(provider_id: str, current_user: CurrentUser, session: AuthSession) -> JSONResponse:
	"""Отвязать внешнего провайдера от текущего аккаунта."""
	try:
		await unlink_provider(session, current_user, provider_id)
	except AuthError as exc:
		await session.rollback()
		return JSONResponse(status_code=409, content={"detail": exc.message})

	return JSONResponse(content={"message": "Провайдер отвязан от аккаунта."})


router.include_router(mutations)