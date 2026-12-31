# tests/python/game_systems/test_element_lock_routes.py

"""HTTP-маршруты сессионных блокировок элементов черновика (ПР-07).

Проверяются три эндпоинта: чтение состояния блокировки, захват/продление
и освобождение. Блокировка удерживает элемент за редактором между
транзакциями, но сама по себе не даёт права записи — право проверяется
сервисами черновиков при вызове ``require_editable``.
"""

from __future__ import annotations

import unittest
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, patch
from uuid import uuid4

from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient

from backend.app.infrastructure.database.session import get_async_session
from backend.app.modules.auth.dependencies import get_current_user
from backend.app.modules.game_systems import errors
from backend.app.modules.game_systems.routers import element_locks
from backend.app.modules.game_systems.services import access_service, element_lock_service
from backend.app.web.csrf import enforce_csrf


class ElementLockRouteTests(unittest.IsolatedAsyncioTestCase):
	async def asyncSetUp(self):
		self.app = FastAPI()
		self.app.include_router(element_locks.router)

		self.user = SimpleNamespace(id=uuid4())

		async def logged_in():
			return self.user

		async def fake_session():
			# Сессия с методами commit/rollback для тестов.
			session = SimpleNamespace()
			session.commit = AsyncMock()
			session.rollback = AsyncMock()
			return session

		async def csrf_ok():
			# CSRF-защита отключена в тестах маршрутов.
			return None

		self.app.dependency_overrides[get_current_user] = logged_in
		self.app.dependency_overrides[get_async_session] = fake_session
		self.app.dependency_overrides[enforce_csrf] = csrf_ok

		self.client = AsyncClient(transport=ASGITransport(app=self.app), base_url="http://test")
		self.addAsyncCleanup(self.client.aclose)

	async def test_get_lock_returns_state(self):
		"""GET /locks/{element} возвращает текущую блокировку или null."""
		system_id = uuid4()
		lock = SimpleNamespace(
			system_id=system_id,
			element="mechanic",
			owner_id=self.user.id,
			acquired_at=datetime.now(timezone.utc),
			expires_at=datetime.now(timezone.utc) + timedelta(minutes=5),
		)

		access = AsyncMock()
		get_state = AsyncMock(return_value=lock)

		with patch.object(access_service, "require_system_access", access), \
		     patch.object(element_lock_service, "get_state", get_state):
			response = await self.client.get(f"/game-systems/items/{system_id}/locks/mechanic")

		self.assertEqual(response.status_code, 200, response.text)
		body = response.json()
		self.assertEqual(body["element"], "mechanic")
		self.assertEqual(body["owner_id"], str(self.user.id))

	async def test_get_lock_returns_null_when_not_locked(self):
		"""GET возвращает null, если блокировки нет."""
		system_id = uuid4()

		access = AsyncMock()
		get_state = AsyncMock(return_value=None)

		with patch.object(access_service, "require_system_access", access), \
		     patch.object(element_lock_service, "get_state", get_state):
			response = await self.client.get(f"/game-systems/items/{system_id}/locks/text")

		self.assertEqual(response.status_code, 200, response.text)
		self.assertIsNone(response.json())

	async def test_acquire_lock_creates_lock(self):
		"""POST /locks/{element} захватывает блокировку."""
		system_id = uuid4()
		lock = SimpleNamespace(
			system_id=system_id,
			element="mechanic",
			owner_id=self.user.id,
			acquired_at=datetime.now(timezone.utc),
			expires_at=datetime.now(timezone.utc) + timedelta(minutes=5),
		)

		access = AsyncMock()
		acquire = AsyncMock(return_value=lock)

		with patch.object(access_service, "require_system_access", access), \
		     patch.object(element_lock_service, "acquire", acquire):
			response = await self.client.post(
				f"/game-systems/items/{system_id}/locks/mechanic",
				json={"hold_seconds": 300},
			)

		self.assertEqual(response.status_code, 201, response.text)
		body = response.json()
		self.assertEqual(body["element"], "mechanic")
		acquire.assert_awaited_once()

	async def test_acquire_lock_conflict_when_held_by_other(self):
		"""POST отклоняется, если элемент удерживается другим редактором."""
		system_id = uuid4()

		access = AsyncMock()
		acquire = AsyncMock(side_effect=errors.GameSystemRulesConflict("Элемент удерживается другим редактором"))

		with patch.object(access_service, "require_system_access", access), \
		     patch.object(element_lock_service, "acquire", acquire):
			response = await self.client.post(
				f"/game-systems/items/{system_id}/locks/mechanic",
				json={},
			)

		self.assertEqual(response.status_code, 409)

	async def test_release_lock_deletes_lock(self):
		"""DELETE /locks/{element} освобождает блокировку."""
		system_id = uuid4()

		access = AsyncMock()
		release = AsyncMock(return_value=True)

		with patch.object(access_service, "require_system_access", access), \
		     patch.object(element_lock_service, "release", release):
			response = await self.client.delete(f"/game-systems/items/{system_id}/locks/mechanic")

		self.assertEqual(response.status_code, 204)
		release.assert_awaited_once()
		# Проверяем аргументы, кроме сессии (она создаётся dependency).
		args, kwargs = release.await_args
		self.assertEqual(args[1], system_id)
		self.assertEqual(args[2], "mechanic")
		self.assertEqual(args[3], self.user.id)

	async def test_release_lock_conflict_when_owned_by_other(self):
		"""DELETE отклоняется, если блокировка принадлежит другому."""
		system_id = uuid4()

		access = AsyncMock()
		release = AsyncMock(side_effect=errors.GameSystemRulesConflict("Блокировку может освободить только её владелец"))

		with patch.object(access_service, "require_system_access", access), \
		     patch.object(element_lock_service, "release", release):
			response = await self.client.delete(f"/game-systems/items/{system_id}/locks/text")

		self.assertEqual(response.status_code, 409)

	async def test_invalid_element_returns_conflict(self):
		"""Недопустимый элемент отклоняется сервисом."""
		system_id = uuid4()

		access = AsyncMock()
		get_state = AsyncMock(side_effect=errors.GameSystemRulesConflict("Блокировать можно только элемент механики или текста"))

		with patch.object(access_service, "require_system_access", access), \
		     patch.object(element_lock_service, "get_state", get_state):
			response = await self.client.get(f"/game-systems/items/{system_id}/locks/invalid")

		self.assertEqual(response.status_code, 409)

	async def test_system_not_found_returns_404(self):
		"""Несуществующая система отклоняется."""
		system_id = uuid4()

		access = AsyncMock(side_effect=errors.GameSystemNotFound("Игровая система не найдена"))

		with patch.object(access_service, "require_system_access", access):
			response = await self.client.get(f"/game-systems/items/{system_id}/locks/mechanic")

		self.assertEqual(response.status_code, 404)