# backend/app/modules/games/models/rollback.py

"""Факт отката игровой сессии (ТЗ §8, ПР-24).

ТЗ: «Мастер откатывает всю игру к состоянию перед выбранным действием
открытой сессии во всех сценах... Отменённые действия и последующие реплики
персонажей и НПС удаляются из игровой истории; остаётся факт отката без
перечня отменённых действий. Реплики пользователей, чаты профилей и
административный аудит сохраняются. Закрытые сессии не откатываются».

Строка хранит только сам факт: кто, когда и какую сессию откатил.
Перечень отменённых действий намеренно не сохраняется — это требование ТЗ.
"""

from __future__ import annotations
from datetime import datetime
from uuid import UUID, uuid4
from sqlalchemy import DateTime, ForeignKey, text
from sqlalchemy.dialects.postgresql import UUID as PG_UUID
from sqlalchemy.orm import Mapped, mapped_column
from backend.app.infrastructure.database.base import Base
from backend.app.modules.games.models.lobby import _identity_repr


class GameRollback(Base):
	"""Факт отката открытой сессии к состоянию перед выбранным действием."""

	__tablename__ = "game_rollbacks"

	id: Mapped[UUID] = mapped_column(
		PG_UUID(as_uuid=True),
		primary_key=True,
		default=uuid4,
	)
	session_id: Mapped[UUID] = mapped_column(
		PG_UUID(as_uuid=True),
		ForeignKey("sessions.id", ondelete="CASCADE"),
		nullable=False,
		index=True,
	)
	#: Мастер, выполнивший откат. SET NULL: удаление пользователя не стирает факт.
	actor_id: Mapped[UUID | None] = mapped_column(
		PG_UUID(as_uuid=True),
		ForeignKey("users.id", ondelete="SET NULL"),
		nullable=True,
		index=True,
	)
	created_at: Mapped[datetime] = mapped_column(
		DateTime(timezone=True),
		server_default=text("now()"),
		nullable=False,
	)

	def __repr__(self) -> str:
		return _identity_repr(self, label="GameRollback")