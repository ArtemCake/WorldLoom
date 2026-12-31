# tests/python/maps/test_map_view_page.py

"""HTML-страница просмотра карты: аудио-зоны в контексте.

Страница рендерится с списком аудио-зон карты, чтобы клиент мог отобразить
их и предложить управление. Проверяется контракт: путь отвечает 200,
в контекст попадают карта, целевые игры и список аудио-зон.
"""

from __future__ import annotations

import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, patch
from uuid import uuid4

from fastapi import FastAPI
from fastapi_csrf_protect import CsrfProtect
from httpx import ASGITransport, AsyncClient
from starlette.responses import HTMLResponse

from backend.app.infrastructure.database.session import get_async_session
from backend.app.modules.auth.dependencies import get_current_user
from backend.app.modules.maps import pages
from backend.app.modules.maps.services import audio_zone_service, map_management_service


def map_row(game_id):
	"""Минимальный объект карты для контекста страницы."""
	return SimpleNamespace(
		id=uuid4(),
		game_id=game_id,
		title="Тестовая карта",
		map_type="image_upload",
		fog_of_war_enabled=False,
		background_image_url=None,
	)


def audio_zone_row(map_id):
	"""Минимальная аудио-зона для списка в контексте."""
	return SimpleNamespace(
		id=uuid4(),
		map_id=map_id,
		creator_id=uuid4(),
		geometry_geojson={"type": "Polygon", "coordinates": [[[0, 0], [1, 0], [1, 1], [0, 0]]]},
		sound_source_url="https://example.com/sound.mp3",
		volume_db=-5.0,
		falloff_curve="logarithmic",
		max_distance=100,
		acoustic_material="stone",
		is_looping=True,
		is_muted_by_default=False,
		created_at="2026-01-01T00:00:00Z",
		updated_at="2026-01-01T00:00:00Z",
	)


class MapViewPageTests(unittest.IsolatedAsyncioTestCase):
	async def asyncSetUp(self):
		self.app = FastAPI()
		self.app.include_router(pages.router)

		self.user = SimpleNamespace(id=uuid4())

		async def logged_in():
			return self.user

		async def csrf_dependency():
			return None

		async def fake_session():
			return SimpleNamespace()

		self.app.dependency_overrides[get_current_user] = logged_in
		self.app.dependency_overrides[CsrfProtect] = csrf_dependency
		self.app.dependency_overrides[get_async_session] = fake_session

		self.client = AsyncClient(transport=ASGITransport(app=self.app), base_url="http://test")
		self.addAsyncCleanup(self.client.aclose)

	def render(self):
		return Mock(return_value=HTMLResponse("<main></main>"))

	async def test_page_renders_map_view_template(self):
		"""Страница рендерится с шаблоном maps/map_view.html."""
		game_id = uuid4()
		campaign_map = map_row(game_id)
		target_games = []
		audio_zones = [audio_zone_row(campaign_map.id)]

		async def fake_get_map(session, map_id, user_id):
			return campaign_map

		async def fake_list_target_games(session, user_id, game_id):
			return target_games

		async def fake_list_zones(session, map_id, user_id):
			return audio_zones

		renderer = self.render()

		# Подменяем только нужные функции; аутентификация и CSRF уже переопределены.
		with patch.object(pages, "render_page", renderer), \
		     patch.object(map_management_service, "get_map", fake_get_map), \
		     patch.object(map_management_service, "list_target_games", fake_list_target_games), \
		     patch.object(audio_zone_service, "list_zones_for_map", fake_list_zones):
			response = await self.client.get(f"/maps/{campaign_map.id}/view")

		self.assertEqual(response.status_code, 200, response.text)
		self.assertEqual(renderer.call_args.args[1], "maps/map_view.html")

		context = renderer.call_args.args[2]
		self.assertIs(context["campaign_map"], campaign_map)
		self.assertEqual(context["target_games"], target_games)
		self.assertEqual(len(context["audio_zones"]), 1)
		self.assertIs(context["audio_zones"][0], audio_zones[0])

	async def test_page_with_no_audio_zones(self):
		"""Страница без аудио-зон рендерится с пустым списком."""
		game_id = uuid4()
		campaign_map = map_row(game_id)

		async def fake_get_map(session, map_id, user_id):
			return campaign_map

		async def fake_list_target_games(session, user_id, game_id):
			return []

		async def fake_list_zones(session, map_id, user_id):
			return []

		renderer = self.render()

		with patch.object(pages, "render_page", renderer), \
		     patch.object(map_management_service, "get_map", fake_get_map), \
		     patch.object(map_management_service, "list_target_games", fake_list_target_games), \
		     patch.object(audio_zone_service, "list_zones_for_map", fake_list_zones):
			response = await self.client.get(f"/maps/{campaign_map.id}/view")

		self.assertEqual(response.status_code, 200, response.text)

		context = renderer.call_args.args[2]
		self.assertEqual(len(context["audio_zones"]), 0)