# tests/python/games/test_proposal_pages.py

"""HTML-страница предложений изменений листов: маршрут и контекст.

Страница отдаёт список листов игры и поданных предложений, а форму создания
и работу с API выполняет клиент через JavaScript. Проверяется контракт:
путь отвечает 200, вызывается нужный шаблон, в контекст попадают игра, листы,
предложения и признак мастера.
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
from backend.app.modules.games import pages
from backend.app.modules.games.services import lobby_service, sheet_proposal_service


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


def sheet_row(player_id):
	"""Минимальный лист для списка в контексте."""
	return SimpleNamespace(id=uuid4(), player_id=player_id)


def proposal_row(author_id, status="pending"):
	"""Минимальная модель предложения для списка в контексте."""
	from datetime import datetime, timezone

	proposal_id = uuid4()
	sheet_id = uuid4()
	game_id = uuid4()

	# Модель GameSheetProposal с atributos для ProposalRead.from_model.
	return SimpleNamespace(
		id=proposal_id,
		game_id=game_id,
		sheet_id=sheet_id,
		author_id=author_id,
		status=status,
		message="Тестовое сообщение",
		base_revision=1,
		preview_json={
			"base_revision": 1,
			"attributes": [{"code": "strength", "current": 8, "proposed": 10}],
			"derived_before": {"athletics": 16},
			"derived_after": {"athletics": 20},
		},
		decided_by=None,
		decided_at=None,
		created_at=datetime.now(timezone.utc),
		items=[
			SimpleNamespace(
				id=uuid4(),
				attribute_code="strength",
				proposed_value=10,
				status="pending",
				decided_at=None,
			)
		],
	)


class ProposalPageTests(unittest.IsolatedAsyncioTestCase):
	async def asyncSetUp(self):
		self.app = FastAPI()
		self.app.include_router(pages.router)

		async def csrf_dependency():
			return None

		async def fake_session():
			# Сессия с методом execute для запроса листов.
			session = SimpleNamespace()

			async def execute(statement):
				# По умолчанию возвращаем пустой список листов.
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
		"""Аноним не получает доступ к странице предложений."""
		response = await self.client.get(f"/games/{uuid4()}/sheet-proposals")

		# FastAPI вернёт 401 или 403 в зависимости от настроек аутентификации.
		self.assertIn(response.status_code, (401, 403))

	async def test_page_renders_proposals_template(self):
		"""Страница рендерится с шаблоном games/proposals.html."""
		user = SimpleNamespace(id=uuid4())
		game = game_row(user.id)
		sheets = [sheet_row(user.id)]
		proposals = [proposal_row(user.id)]

		async def logged_in():
			return user

		async def fake_get_game(session, game_id, user_id):
			return game

		async def fake_list_proposals(session, game_id, user_id):
			return proposals

		async def fake_execute(statement):
			# Мокируем запрос листов: вернём список SimpleNamespace с id и player_id.
			return SimpleNamespace(all=lambda: sheets)

		self.app.dependency_overrides[get_current_user] = logged_in
		renderer = self.render()

		# Подменяем execute на уровне сессии, которая приходит через dependency.
		original_get_session = self.app.dependency_overrides[get_async_session]

		async def session_with_sheets():
			session = await original_get_session()
			session.execute = fake_execute
			return session

		self.app.dependency_overrides[get_async_session] = session_with_sheets

		with patch.object(pages, "render_page", renderer), \
		     patch.object(lobby_service, "get_game", fake_get_game), \
		     patch.object(sheet_proposal_service, "list_proposals", fake_list_proposals):
			response = await self.client.get(f"/games/{game.id}/sheet-proposals")

		self.assertEqual(response.status_code, 200, response.text)
		self.assertEqual(renderer.call_args.args[1], "games/proposals.html")

		context = renderer.call_args.args[2]
		self.assertIs(context["game"], game)
		self.assertIs(context["is_game_master"], True)
		self.assertEqual(len(context["sheets"]), 1)
		self.assertEqual(context["sheets"][0]["player_id"], str(user.id))
		self.assertEqual(len(context["proposals"]), 1)

	async def test_non_master_sees_own_proposals_only(self):
		"""Не-мастер видит страницу, но список предложений фильтруется сервисом."""
		master = SimpleNamespace(id=uuid4())
		player = SimpleNamespace(id=uuid4())
		game = game_row(master.id)
		sheets = [sheet_row(player.id)]
		proposals = [proposal_row(player.id)]  # Только предложения игрока.

		async def logged_in():
			return player

		async def fake_get_game(session, game_id, user_id):
			return game

		async def fake_list_proposals(session, game_id, user_id):
			# Сервис уже фильтрует: не-мастер видит только свои предложения.
			self.assertEqual(user_id, player.id)
			return proposals

		async def fake_execute(statement):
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
		     patch.object(sheet_proposal_service, "list_proposals", fake_list_proposals):
			response = await self.client.get(f"/games/{game.id}/sheet-proposals")

		self.assertEqual(response.status_code, 200, response.text)

		context = renderer.call_args.args[2]
		self.assertIs(context["is_game_master"], False)
		self.assertEqual(len(context["proposals"]), 1)

	async def test_page_with_no_sheets(self):
		"""Страница без листов рендерится с пустым списком."""
		user = SimpleNamespace(id=uuid4())
		game = game_row(user.id)

		async def logged_in():
			return user

		async def fake_get_game(session, game_id, user_id):
			return game

		async def fake_list_proposals(session, game_id, user_id):
			return []

		self.app.dependency_overrides[get_current_user] = logged_in
		renderer = self.render()

		# Сессия из asyncSetUp уже возвращает пустой список листов.
		with patch.object(pages, "render_page", renderer), \
		     patch.object(lobby_service, "get_game", fake_get_game), \
		     patch.object(sheet_proposal_service, "list_proposals", fake_list_proposals):
			response = await self.client.get(f"/games/{game.id}/sheet-proposals")

		self.assertEqual(response.status_code, 200, response.text)

		context = renderer.call_args.args[2]
		self.assertEqual(len(context["sheets"]), 0)
		self.assertEqual(len(context["proposals"]), 0)