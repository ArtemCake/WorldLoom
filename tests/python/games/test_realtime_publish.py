# tests/python/games/test_realtime_publish.py

"""Юнит-тесты публикации событий игрового стола подписчикам SSE.

Проверяется контракт хелпера маршрутов game_state: событие уходит в
event_bus с идентификатором игры, сессии и действием; пропавшая сессия
событие пропускает (операция уже зафиксирована).
"""

import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch
from uuid import uuid4

from backend.app.modules.games.routers import game_state


def _mock_session(game_id):
	"""Сессия, execute которой возвращает game_id (или None)."""
	result = SimpleNamespace(scalar_one_or_none=lambda: game_id)
	return SimpleNamespace(execute=AsyncMock(return_value=result))


class PublishSessionEventTests(unittest.IsolatedAsyncioTestCase):
	async def test_publish_sends_event_with_session_payload(self):
		game_id = uuid4()
		session_id = uuid4()
		session = _mock_session(game_id)

		with patch.object(game_state.event_bus, "publish", new_callable=AsyncMock) as publish:
			await game_state._publish_session_event(session, session_id, "combat.state_changed", "started")

		publish.assert_awaited_once_with(
			game_id,
			"combat.state_changed",
			{"session_id": str(session_id), "action": "started"},
		)

	async def test_publish_includes_action_for_token_events(self):
		game_id = uuid4()
		session_id = uuid4()
		session = _mock_session(game_id)

		with patch.object(game_state.event_bus, "publish", new_callable=AsyncMock) as publish:
			await game_state._publish_session_event(session, session_id, "map.token_moved", "moved")

		publish.assert_awaited_once_with(
			game_id,
			"map.token_moved",
			{"session_id": str(session_id), "action": "moved"},
		)

	async def test_publish_skips_missing_session(self):
		session = _mock_session(None)

		with patch.object(game_state.event_bus, "publish", new_callable=AsyncMock) as publish:
			await game_state._publish_session_event(session, uuid4(), "map.token_moved", "deleted")

		publish.assert_not_awaited()

	async def test_publish_queries_session_game(self):
		game_id = uuid4()
		session = _mock_session(game_id)

		with patch.object(game_state.event_bus, "publish", new_callable=AsyncMock):
			await game_state._publish_session_event(session, uuid4(), "session.state_changed", "ended")

		session.execute.assert_awaited_once()


if __name__ == "__main__":
	unittest.main()
