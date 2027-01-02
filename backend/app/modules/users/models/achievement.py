# backend/app/modules/users/models/achievement.py

"""ORM-модель прогресса пользователя по достижениям."""

from __future__ import annotations

from datetime import datetime
from uuid import UUID, uuid4

from sqlalchemy import (Boolean, CheckConstraint, DateTime, ForeignKey, Integer, String, func)
from sqlalchemy.dialects.postgresql import UUID as PG_UUID
from sqlalchemy.orm import Mapped, mapped_column, relationship

from backend.app.infrastructure.database.base import Base


class UserAchievement(Base):
	"""Прогресс пользователя по одному достижению из каталога."""

	__tablename__ = "user_achievements"
	__table_args__ = (
		CheckConstraint("progress >= 0", name="ck_user_achievement_progress_non_negative"),
	)

	id: Mapped[UUID] = mapped_column(
		PG_UUID(as_uuid=True),
		primary_key=True,
		default=uuid4,
	)
	user_id: Mapped[UUID] = mapped_column(
		PG_UUID(as_uuid=True),
		ForeignKey("users.id", ondelete="CASCADE"),
		nullable=False,
		index=True,
	)
	achievement_code: Mapped[str] = mapped_column(
		String(64),
		nullable=False,
	)
	progress: Mapped[int] = mapped_column(
		Integer,
		nullable=False,
		default=0,
		server_default="0",
	)
	is_completed: Mapped[bool] = mapped_column(
		Boolean,
		nullable=False,
		default=False,
	)
	completed_at: Mapped[datetime | None] = mapped_column(
		DateTime(timezone=True),
		nullable=True,
	)
	created_at: Mapped[datetime] = mapped_column(
		DateTime(timezone=True),
		server_default=func.now(),
		nullable=False,
	)
	updated_at: Mapped[datetime] = mapped_column(
		DateTime(timezone=True),
		server_default=func.now(),
		onupdate=func.now(),
		nullable=False,
	)

	user: Mapped["User"] = relationship(
		"User",
		back_populates="achievements",
	)