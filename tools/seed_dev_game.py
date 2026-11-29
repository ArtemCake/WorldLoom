# tools/seed_dev_game.py

"""Создать игровую систему, игру и сессию для ручной проверки UI (dev)."""

from __future__ import annotations

import asyncio

from sqlalchemy import select

from backend.app.core.crypto import CryptoService
from backend.app.core.settings import get_settings
from backend.app.infrastructure.database.model_registry import configure_models
from backend.app.infrastructure.database.session import Database
from backend.app.modules.game_systems.models.game_systems import GameSystem
from backend.app.modules.games.models.lobby import Game, Session
from backend.app.modules.users.models.user import User


async def main() -> None:
	configure_models()
	settings = get_settings()
	crypto = CryptoService(
		encryption_key=settings.ENCRYPTION_KEY,
		email_hash_key=settings.EMAIL_HASH_KEY,
	)
	email_hash = crypto.hash_email(settings.ADMIN_EMAIL)
	database = Database(settings.DATABASE_URL)

	try:
		async with database.session() as session:
			admin = (
				await session.execute(select(User).where(User.email_hash == email_hash))
			).scalar_one_or_none()

			if admin is None:
				raise SystemExit(f"Админ {settings.ADMIN_EMAIL} не найден")

			system = (
				await session.execute(
					select(GameSystem).where(GameSystem.name == "Тестовая система")
				)
			).scalar_one_or_none()

			if system is None:
				system = GameSystem(name="Тестовая система", slug="test-system", is_active=True)
				session.add(system)
				await session.flush()

			game = (
				await session.execute(
					select(Game).where(Game.master_id == admin.id, Game.title == "Тестовая игра")
				)
			).scalar_one_or_none()

			if game is None:
				game = Game(
					master_id=admin.id,
					system_id=system.id,
					title="Тестовая игра",
					status="active",
					privacy_level="private",
				)
				session.add(game)
				await session.flush()

			game_session = (
				await session.execute(select(Session).where(Session.game_id == game.id))
			).scalar_one_or_none()

			if game_session is None:
				game_session = Session(game_id=game.id, title="Тестовая сессия", is_active=True)
				session.add(game_session)
				await session.flush()

			await session.commit()
			print(f"system: {system.id}")
			print(f"game:   {game.id}")
			print(f"session:{game_session.id}")
			print(f"URL:    /games/{game.id}/play")
	finally:
		await database.dispose()


if __name__ == "__main__":
	asyncio.run(main())
