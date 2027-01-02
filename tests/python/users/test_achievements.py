# tests/python/users/test_achievements.py

"""Достижения и репутация: пересчёт прогресса, фиксация получения, идемпотентность.

Проверяются:
1. Пересчёт на «пустом» пользователе создаёт записи всех достижений с нулевым
   прогрессом и нулевой репутацией.
2. Повторный пересчёт идемпотентен: дубликаты не создаются.
3. Применение прогресса выше цели фиксирует получение и начисляет репутацию.
4. Повторное применение не меняет момент получения и не удваивает репутацию.
5. Откат прогресса ниже цели снимает получение.
6. Выдача списка достижений содержит каталог с прогрессом.
"""

from __future__ import annotations

import os
import unittest
from datetime import datetime, timezone
from uuid import UUID, uuid4

from sqlalchemy import select, text
from sqlalchemy.engine import make_url
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.pool import NullPool

from backend.app.infrastructure.database.model_registry import configure_models

configure_models()

from backend.app.core.settings import WebAppSettings
from backend.app.modules.users.enums import SystemRole
from backend.app.modules.users.models.achievement import UserAchievement
from backend.app.modules.users.models.user import User
from backend.app.modules.users.services.achievements import (
	ACHIEVEMENTS,
	_apply_progress,
	evaluate_user,
	get_user_achievements,
)
from tests.python.rules.pg_support import PostgresTestCase, apply_migrations, require_connection


def database_url():
	raw = os.environ.get("WORLDLOOM_RULES_TEST_URL")
	if not raw:
		raise unittest.SkipTest("Не задан WORLDLOOM_RULES_TEST_URL")
	url = make_url(raw)
	if url.drivername != "postgresql+asyncpg":
		raise RuntimeError("Для тестов требуется подключение postgresql+asyncpg")
	if not url.database or not url.database.endswith(("_test", "_tests")):
		raise RuntimeError("Имя БД должно заканчиваться на _test или _tests")
	return url


class AchievementTests(PostgresTestCase):

	async def asyncSetUp(self):
		url = database_url()
		await require_connection(url)

		self.settings = WebAppSettings()
		self.schema = f"wl_ach_{uuid4().hex}"
		self.engine = None
		self.admin_engine = create_async_engine(url, poolclass=NullPool, hide_parameters=True)
		self.addAsyncCleanup(self.cleanup_database)

		async with self.admin_engine.begin() as connection:
			await connection.execute(text(f'CREATE SCHEMA "{self.schema}"'))

		self.engine = create_async_engine(
			url,
			poolclass=NullPool,
			hide_parameters=True,
			isolation_level="READ COMMITTED",
			connect_args={"server_settings": {
				"search_path": self.schema,
				"lock_timeout": "5000",
				"statement_timeout": "10000",
			}},
		)
		self.sessions = async_sessionmaker(self.engine, expire_on_commit=False)

		async with self.engine.begin() as connection:
			await connection.run_sync(apply_migrations)

	async def cleanup_database(self):
		if self.engine is not None:
			await self.engine.dispose()
		try:
			async with self.admin_engine.begin() as connection:
				await connection.execute(text(f'DROP SCHEMA IF EXISTS "{self.schema}" CASCADE'))
		finally:
			await self.admin_engine.dispose()

	async def create_user(self) -> UUID:
		user_id = uuid4()
		async with self.sessions.begin() as session:
			user = User(
				id=user_id, nickname=f"ach-{uuid4().hex[:12]}", password_hash="hash", is_active=True,
				is_email_verified=False, is_2fa_enabled=False, roles=[SystemRole.PLAYER],
			)
			user.email = f"ach-{uuid4().hex[:8]}@example.com"
			session.add(user)
		return user_id

	async def load_rows(self, user_id: UUID) -> dict[str, UserAchievement]:
		async with self.sessions() as session:
			rows = await session.scalars(select(UserAchievement).where(UserAchievement.user_id == user_id))
			return {row.achievement_code: row for row in rows}

	async def load_user(self, user_id: UUID) -> User | None:
		async with self.sessions() as session:
			return await session.get(User, user_id)

	async def test_evaluate_empty_user_creates_all_rows(self):
		user_id = await self.create_user()

		async with self.sessions() as session:
			result = await evaluate_user(session, user_id)

		self.assertEqual(result.newly_completed, [])
		self.assertEqual(result.reputation, 0)

		rows = await self.load_rows(user_id)
		self.assertEqual(len(rows), len(ACHIEVEMENTS))

		for spec in ACHIEVEMENTS:
			row = rows[spec.code]
			self.assertEqual(row.progress, 0)
			self.assertFalse(row.is_completed)
			self.assertIsNone(row.completed_at)

		user = await self.load_user(user_id)
		self.assertEqual(user.reputation, 0)

	async def test_evaluate_is_idempotent(self):
		user_id = await self.create_user()

		async with self.sessions() as session:
			await evaluate_user(session, user_id)
		async with self.sessions() as session:
			await evaluate_user(session, user_id)

		rows = await self.load_rows(user_id)
		self.assertEqual(len(rows), len(ACHIEVEMENTS))

	async def test_apply_progress_completes_and_awards(self):
		user_id = await self.create_user()
		progress = {"first_game": 1, "first_character": 3}

		async with self.sessions() as session:
			result = await _apply_progress(session, user_id, progress)

		self.assertEqual(sorted(result.newly_completed), ["first_character", "first_game"])
		self.assertEqual(result.reputation, 20)

		rows = await self.load_rows(user_id)
		self.assertTrue(rows["first_game"].is_completed)
		self.assertIsNotNone(rows["first_game"].completed_at)
		self.assertEqual(rows["first_character"].progress, 3)

		user = await self.load_user(user_id)
		self.assertEqual(user.reputation, 20)

	async def test_apply_progress_is_idempotent(self):
		user_id = await self.create_user()
		progress = {"first_game": 1}

		async with self.sessions() as session:
			first = await _apply_progress(session, user_id, progress)
			first_completed_at = (await self.load_rows(user_id))["first_game"].completed_at

		async with self.sessions() as session:
			second = await _apply_progress(session, user_id, progress)

		self.assertEqual(first.newly_completed, ["first_game"])
		self.assertEqual(second.newly_completed, [])
		self.assertEqual(second.reputation, first.reputation)

		rows = await self.load_rows(user_id)
		self.assertEqual(rows["first_game"].completed_at, first_completed_at)

	async def test_apply_progress_reverts_when_counter_drops(self):
		user_id = await self.create_user()

		async with self.sessions() as session:
			await _apply_progress(session, user_id, {"first_game": 1})

		async with self.sessions() as session:
			result = await _apply_progress(session, user_id, {"first_game": 0})

		self.assertEqual(result.newly_completed, [])
		self.assertEqual(result.reputation, 0)

		rows = await self.load_rows(user_id)
		self.assertFalse(rows["first_game"].is_completed)
		self.assertIsNone(rows["first_game"].completed_at)

	async def test_get_user_achievements_returns_catalog(self):
		user_id = await self.create_user()

		async with self.sessions() as session:
			views = await get_user_achievements(session, user_id)

		self.assertEqual(len(views), len(ACHIEVEMENTS))

		by_code = {view.code: view for view in views}
		for spec in ACHIEVEMENTS:
			view = by_code[spec.code]
			self.assertEqual(view.title, spec.title)
			self.assertEqual(view.target, spec.target)
			self.assertEqual(view.reputation_reward, spec.reputation_reward)
			self.assertEqual(view.progress, 0)
			self.assertFalse(view.is_completed)


if __name__ == "__main__":
	unittest.main()