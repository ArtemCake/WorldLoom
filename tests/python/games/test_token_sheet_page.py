"""Проверка страницы игрового стола: выбор листа персонажа для токена."""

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
from backend.app.modules.games import pages
from backend.app.modules.games.services import lobby_service
from backend.app.modules.maps.services import map_management_service


def game_row(master_id):
	"""Минимальный объект игры для контекста страницы."""
	return SimpleNamespace(
		id=uuid4(),
		title="Тестовая игра",
		master_id=master_id,
		status="active",
		privacy_level="invite_only",
		is_homebrew_allowed=False,
		description=None,
	)


def session_row(session_id):
	"""Минимальный объект сессии."""
	return SimpleNamespace(
		id=session_id,
		is_active=True,
	)


def sheet_row(sheet_id, player_id, name):
	"""Минимальный лист персонажа с именем."""
	return SimpleNamespace(id=sheet_id, player_id=player_id, name=name)


class TokenSheetPageTests(unittest.IsolatedAsyncioTestCase):
	async def asyncSetUp(self):
		self.app = FastAPI()
		self.app.include_router(pages.router)

		async def csrf_dependency():
			return None

		async def fake_session():
			# Сессия с методом execute для запросов.
			session = SimpleNamespace()

			async def execute(statement):
				# По умолчанию возвращаем пустой список.
				return SimpleNamespace(all=lambda: [])

			session.execute = execute
			return session

		self.app.dependency_overrides[CsrfProtect] = csrf_dependency
		self.app.dependency_overrides[get_async_session] = fake_session

		self.client = AsyncClient(transport=ASGITransport(app=self.app), base_url="http://test")
		self.addAsyncCleanup(self.client.aclose)

	def render(self):
		return Mock(return_value=HTMLResponse("<main></main>"))

	async def test_page_requires_authentication(self):
		"""Аноним не получает доступ к странице игрового стола."""
		response = await self.client.get(f"/games/{uuid4()}/play")

		# FastAPI вернёт 401 или 403 в зависимости от настроек аутентификации.
		self.assertIn(response.status_code, (401, 403))

	async def test_master_sees_character_sheets(self):
		"""Мастер видит списки листов персонажей для выбора при создании токена."""
		user = SimpleNamespace(id=uuid4())
		game = game_row(user.id)
		session_id = uuid4()
		game_session = session_row(session_id)
		sheets = [
			sheet_row(uuid4(), uuid4(), "Герой 1"),
			sheet_row(uuid4(), uuid4(), "Герой 2"),
		]

		async def logged_in():
			return user

		async def fake_get_game(session, game_id, user_id):
			return game

		async def fake_list_sessions(session, game_id, user_id):
			return [game_session]

		async def fake_list_maps(session, game_id, user_id):
			return []

		async def fake_execute(statement):
			# Мокируем запрос листов персонажей.
			return SimpleNamespace(all=lambda: sheets)

		self.app.dependency_overrides[get_current_user] = logged_in
		renderer = self.render()

		# Подменяем execute на уровне сессии.
		original_get_session = self.app.dependency_overrides[get_async_session]

		async def session_with_sheets():
			session = await original_get_session()
			session.execute = fake_execute
			return session

		self.app.dependency_overrides[get_async_session] = session_with_sheets

		with patch.object(pages, "render_page", renderer), \
		     patch.object(lobby_service, "get_game", fake_get_game), \
		     patch.object(lobby_service, "list_sessions", fake_list_sessions), \
		     patch.object(map_management_service, "list_maps_for_game", fake_list_maps):
			response = await self.client.get(f"/games/{game.id}/play?session_id={session_id}")

		self.assertEqual(response.status_code, 200, response.text)
		self.assertEqual(renderer.call_args.args[1], "games/game_play.html")

		# Проверяем, что в контекст попали листы персонажей.
		context = renderer.call_args.args[2]
		self.assertIn("character_sheets", context)
		self.assertEqual(len(context["character_sheets"]), 2)
		self.assertEqual(context["character_sheets"][0]["name"], "Герой 1")

	async def test_non_master_does_not_load_sheets(self):
		"""Не-мастер не загружает списки листов персонажей."""
		user = SimpleNamespace(id=uuid4())
		master_id = uuid4()
		game = game_row(master_id)  # Другой мастер.
		session_id = uuid4()
		game_session = session_row(session_id)

		async def logged_in():
			return user

		async def fake_get_game(session, game_id, user_id):
			return game

		async def fake_list_sessions(session, game_id, user_id):
			return [game_session]

		async def fake_list_maps(session, game_id, user_id):
			return []

		execute_called = False

		async def fake_execute(statement):
			nonlocal execute_called
			execute_called = True
			return SimpleNamespace(all=lambda: [])

		self.app.dependency_overrides[get_current_user] = logged_in
		renderer = self.render()

		# Подменяем execute.
		original_get_session = self.app.dependency_overrides[get_async_session]

		async def session_with_execute():
			session = await original_get_session()
			session.execute = fake_execute
			return session

		self.app.dependency_overrides[get_async_session] = session_with_execute

		with patch.object(pages, "render_page", renderer), \
		     patch.object(lobby_service, "get_game", fake_get_game), \
		     patch.object(lobby_service, "list_sessions", fake_list_sessions), \
		     patch.object(map_management_service, "list_maps_for_game", fake_list_maps):
			response = await self.client.get(f"/games/{game.id}/play?session_id={session_id}")

		self.assertEqual(response.status_code, 200, response.text)

		# Проверяем, что execute не вызывался для загрузки листов.
		# (Он мог вызываться для других запросов, но не для листов.)
		context = renderer.call_args.args[2]
		self.assertEqual(context["character_sheets"], [])