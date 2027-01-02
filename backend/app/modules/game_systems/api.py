# backend/app/modules/game_systems/api.py

"""Сборка пользовательского каталога и перенесённых HTTP-маршрутов правил."""

from fastapi import APIRouter

from backend.app.modules.catalog.api import router as catalog_router
from backend.app.modules.catalog.import_api import router as import_router
from backend.app.modules.catalog.lore_api import router as lore_router
from backend.app.modules.catalog.npc_api import router as npc_catalog_router
from backend.app.modules.catalog.reference_api import router as reference_router
from backend.app.modules.catalog.reference_extra_api import router as reference_extra_router
from backend.app.modules.game_systems.routers.calculations import router as calculations_router
from backend.app.modules.game_systems.routers.element_locks import router as element_locks_router
from backend.app.modules.game_systems.routers.systems import router as systems_router

router = APIRouter()
router.include_router(catalog_router)
router.include_router(npc_catalog_router)
router.include_router(lore_router)
router.include_router(reference_router)
# Порядок важен: маршруты ``/reference/{kind}`` подключаются после явных
# ``/reference/races`` и остальных, чтобы не перехватывать базовый набор.
router.include_router(reference_extra_router)
router.include_router(import_router)
router.include_router(calculations_router)
router.include_router(systems_router)
router.include_router(element_locks_router)
