# backend/app/modules/media/pages.py

"""HTML-страница медиатеки.

API медиа-модуля занимает префикс ``/media``, поэтому страница живёт на
том же пути ``/media`` (у API нет маршрута с этим путём — только
``/media/assets`` и ``/media/ai-jobs``). Страница отдаёт оболочку: загрузку
файла, список ассетов и чтение заданий AI-генерации выполняет клиент через
существующие JSON-API.
"""

from typing import Annotated
from fastapi import APIRouter, Depends, Request
from fastapi_csrf_protect import CsrfProtect
from starlette.responses import HTMLResponse
from backend.app.core.settings import WebAppSettings
from backend.app.modules.auth.dependencies import get_optional_user
from backend.app.modules.auth.http import get_auth_settings
from backend.app.modules.users.models.user import User
from backend.app.web.rendering import render_page

OptionalUser = Annotated[User | None, Depends(get_optional_user)]
PageCsrf = Annotated[CsrfProtect, Depends()]
MediaSettings = Annotated[WebAppSettings, Depends(get_auth_settings)]

router = APIRouter(tags=["media-pages"])


@router.get("/media", response_class=HTMLResponse, name="media_page", operation_id="getMediaPage")
async def media_page(request: Request, user: OptionalUser, csrf_protect: PageCsrf, settings: MediaSettings) -> HTMLResponse:
	context = {"user": user, "media_max_bytes": settings.MEDIA_MAX_BYTES}
	response = render_page(request, "media/library.html", context, csrf_protect)
	response.headers["Cache-Control"] = "no-store"
	return response