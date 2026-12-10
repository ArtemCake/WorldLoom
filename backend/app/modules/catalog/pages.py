# backend/app/modules/catalog/pages.py

"""HTML-страницы справочников каталога.

Ссылки меню (``/races``, ``/spells``, ``/bestiary`` и остальные) раньше вели в
никуда. Здесь для них собираются страницы-оболочки: сервер отдаёт шаблон, а
данные подгружает клиент через уже существующие JSON-API справочников.

Страница справочника одна на все виды — вид задаётся атрибутом
``data-catalog-kind``, поэтому добавление нового справочника сводится к строке в
``REFERENCE_PAGES`` и не требует нового шаблона.
"""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends, Request
from fastapi_csrf_protect import CsrfProtect
from starlette.responses import HTMLResponse

from backend.app.modules.auth.dependencies import get_optional_user
from backend.app.modules.users.models.user import User
from backend.app.web.rendering import render_page


OptionalUser = Annotated[User | None, Depends(get_optional_user)]
PageCsrf = Annotated[CsrfProtect, Depends()]

router = APIRouter(tags=["catalog-pages"])


# Путь -> (вид справочника, заголовок, подпись)
REFERENCE_PAGES: dict[str, tuple[str, str, str]] = {
    "bestiary": ("creatures", "Бестиарий", "Существа и монстры игровых систем"),
    "spells": ("spells", "Заклинания", "Заклинания всех уровней и школ"),
    "magic-schools": ("magic-schools", "Школы магии", "Школы и традиции магии"),
    "races": ("races", "Расы", "Расы персонажей"),
    "classes": ("classes", "Классы", "Классы персонажей"),
    "subclasses": ("subclasses", "Подклассы", "Специализации классов"),
    "backgrounds": ("backgrounds", "Предыстории", "Предыстории персонажей"),
    "traits": ("feats", "Черты", "Черты и особенности"),
    "origins": ("origins", "Происхождения", "Происхождения персонажей"),
    "abilities": ("abilities", "Способности", "Активные и пассивные способности"),
    "equipment": ("equipment", "Снаряжение", "Оружие, броня и предметы"),
    "languages": ("languages", "Языки", "Языки и письменности"),
    "effects": ("effects", "Эффекты", "Состояния и длительные эффекты"),
}


def _render_reference(request: Request, user: User | None, csrf_protect: CsrfProtect, kind: str, title: str, subtitle: str) -> HTMLResponse:
    context = {
        "user": user,
        "catalog_kind": kind,
        "catalog_title": title,
        "catalog_subtitle": subtitle,
    }
    return render_page(request, "catalog/reference.html", context, csrf_protect)


def _reference_page(kind: str, title: str, subtitle: str):
    async def page(request: Request, user: OptionalUser, csrf_protect: PageCsrf) -> HTMLResponse:
        return _render_reference(request, user, csrf_protect, kind, title, subtitle)

    page.__name__ = f"catalog_{kind.replace('-', '_')}_page"
    return page


for _path, (_kind, _title, _subtitle) in REFERENCE_PAGES.items():
    router.add_api_route(
        f"/{_path}",
        _reference_page(_kind, _title, _subtitle),
        methods=["GET"],
        response_class=HTMLResponse,
        name=f"catalog_{_path.replace('-', '_')}_page",
        operation_id=f"getCatalog{_path.title().replace('-', '')}Page",
    )


@router.get("/npcs", response_class=HTMLResponse, name="catalog_npcs_page", operation_id="getCatalogNpcsPage")
async def npcs_page(request: Request, user: OptionalUser, csrf_protect: PageCsrf) -> HTMLResponse:
    return render_page(request, "catalog/npcs.html", {"user": user}, csrf_protect)


@router.get("/lore", response_class=HTMLResponse, name="catalog_lore_page", operation_id="getCatalogLorePage")
async def lore_page(request: Request, user: OptionalUser, csrf_protect: PageCsrf) -> HTMLResponse:
    return render_page(request, "catalog/lore.html", {"user": user}, csrf_protect)


@router.get("/friends", response_class=HTMLResponse, name="friends_page", operation_id="getFriendsPage")
async def friends_page(request: Request, user: OptionalUser, csrf_protect: PageCsrf) -> HTMLResponse:
    return render_page(request, "catalog/friends.html", {"user": user}, csrf_protect)


@router.get("/dm-tools", response_class=HTMLResponse, name="dm_tools_page", operation_id="getDmToolsPage")
async def dm_tools_page(request: Request, user: OptionalUser, csrf_protect: PageCsrf) -> HTMLResponse:
    return render_page(request, "catalog/dm-tools.html", {"user": user}, csrf_protect)


@router.get("/content-management", response_class=HTMLResponse, name="content_management_page", operation_id="getContentManagementPage")
async def content_management_page(request: Request, user: OptionalUser, csrf_protect: PageCsrf) -> HTMLResponse:
    return render_page(request, "catalog/content-management.html", {"user": user}, csrf_protect)
