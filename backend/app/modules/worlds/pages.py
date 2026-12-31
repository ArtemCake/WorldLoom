# backend/app/modules/worlds/pages.py

"""HTML-страница игровых миров.

API-роутер миров занят префиксом ``/worlds``, поэтому страница живёт на
отдельном пути ``/my-worlds`` и не конфликтует с JSON-эндпоинтами. Страница
отдаёт оболочку: список миров с фильтрами, создание и правка карточки
выполняет клиент через существующие JSON-API (``/worlds`` и ``/game-systems``).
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

router = APIRouter(tags=["world-pages"])


@router.get("/my-worlds", response_class=HTMLResponse, name="my_worlds_page", operation_id="getMyWorldsPage")
async def my_worlds_page(request: Request, user: OptionalUser, csrf_protect: PageCsrf) -> HTMLResponse:
	response = render_page(request, "worlds/my-worlds.html", {"user": user}, csrf_protect)
	response.headers["Cache-Control"] = "no-store"
	return response