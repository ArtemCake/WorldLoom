# backend/app/modules/characters/pages.py

"""HTML-страница собственных персонажей.

API-роутер персонажей занят префиксом ``/characters``, поэтому страница
живёт на отдельном пути ``/my-characters`` и не конфликтует с JSON-эндпоинтами.
Страница отдаёт оболочку: список, создание и редактирование состояния
выполняет клиент через существующие JSON-API (``/characters``, публикации
механики и список игр).
"""

from typing import Annotated
from fastapi import APIRouter, Depends, Request
from fastapi_csrf_protect import CsrfProtect
from starlette.responses import HTMLResponse
from backend.app.modules.auth.dependencies import get_optional_user
from backend.app.modules.users.models.user import User
from backend.app.web.rendering import render_page

OptionalUser = Annotated[User | None, Depends(get_optional_user)]
PageCsrf = Annotated[CsrfProtect, Depends()]

router = APIRouter(tags=["character-pages"])


@router.get("/my-characters", response_class=HTMLResponse, name="my_characters_page", operation_id="getMyCharactersPage")
async def my_characters_page(request: Request, user: OptionalUser, csrf_protect: PageCsrf) -> HTMLResponse:
	response = render_page(request, "characters/my-characters.html", {"user": user}, csrf_protect)
	response.headers["Cache-Control"] = "no-store"
	return response