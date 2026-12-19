# backend/app/modules/games/services/rollback_service.py

"""Откат игровой сессии (ТЗ §8, ПР-24).

Правила отката:

* откатывает только мастер открытой сессии: закрытые сессии не откатываются;
* откат действует сразу во всех каналах (сценах) сессии;
* игровые реплики (НПС и персонажи, ``sender_id IS NULL``) удаляются из
  игровой истории вместе с выбранным действием и всем, что было после него;
* реплики пользователей (``sender_id NOT NULL``) сохраняются;
* остаётся только факт отката (``GameRollback``) без перечня отменённых
  действий; чаты профилей и административный аудит откат не затрагивает.

Выполняет flush, но не commit и не rollback.
"""

from __future__ import annotations
from uuid import UUID
from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import lazyload
from backend.app.modules.games import errors
from backend.app.modules.games.models.communication import Chat, Message
from backend.app.modules.games.models.rollback import GameRollback
from backend.app.modules.games.services import game_state_access as access


async def rollback_session(session: AsyncSession, session_id: UUID, actor_id: UUID, *,
                           before_message_id: UUID) -> GameRollback:
	"""Откатить открытую сессию к состоянию перед выбранным действием."""
	await access.get_session_context(
		session, session_id, actor_id,
		write=True, master_only=True, require_active=True,
	)

	anchor = (
		await session.execute(
			select(Message)
			.join(Chat, Chat.id == Message.chat_id)
			.where(Message.id == before_message_id, Chat.session_id == session_id)
			.options(lazyload("*"))
		)
	).scalar_one_or_none()

	if anchor is None:
		raise errors.GameNotFound("Указанное действие не найдено в этой сессии")

	# Игровые реплики к состоянию перед выбранным действием удаляются во всех
	# каналах сессии. Сравнение ">=" включает и саму реплику-якорь: выбранное
	# действие отменяется вместе со всем, что было после него. Реплики
	# пользователей (sender_id NOT NULL) откат не затрагивает.
	await session.execute(
		delete(Message)
		.where(
			Message.chat_id.in_(select(Chat.id).where(Chat.session_id == session_id)),
			Message.sender_id.is_(None),
			Message.created_at >= anchor.created_at,
		)
	)

	fact = GameRollback(session_id=session_id, actor_id=actor_id)
	session.add(fact)
	await session.flush()

	return fact