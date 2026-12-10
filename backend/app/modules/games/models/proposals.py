# backend/app/modules/games/models/proposals.py

"""Межсессионные предложения изменений листа персонажа (ТЗ §6.1, ПР-12).

ТЗ: «Между сессиями мастер готовит кампанию, не переписывая историю.
Игрок подаёт изменения на согласование отдельным набором с предпросмотром.
Мастер принимает или отклоняет набор целиком или частично; неподтверждённые
предложения отменяются при начале следующей сессии и не смешиваются с
переносимыми игровыми запросами».

Отдельный набор — это отдельная таблица: предложения намеренно не лежат в
game_join_requests и game_master_transfers, чтобы отмена при начале сессии
не задела переносимые запросы. Предложение хранит черновик изменений
(атрибуты числового состояния) и предпросмотр, посчитанный сервером на
момент подачи: мастер решает по факту расчёта, а не по обещанию клиента.
"""

from __future__ import annotations
from datetime import datetime
from uuid import UUID, uuid4
from sqlalchemy import CheckConstraint, DateTime, ForeignKey, Index, Integer, String, Text, text
from sqlalchemy.dialects.postgresql import JSONB, UUID as PG_UUID
from sqlalchemy.orm import Mapped, mapped_column, relationship
from backend.app.infrastructure.database.base import Base
from backend.app.modules.games.models.lobby import _identity_repr

#: Состояния набора: решение мастера переводит набор из pending в одно из закрытых.
PROPOSAL_STATUSES = (
	"pending",
	"accepted",
	"partially_accepted",
	"rejected",
	"cancelled",
)
#: Состояния отдельного изменения внутри набора.
PROPOSAL_ITEM_STATUSES = ("pending", "accepted", "rejected")


class GameSheetProposal(Base):
	"""Набор изменений листа, поданный игроком на согласование мастеру."""

	__tablename__ = "game_sheet_proposals"
	__table_args__ = (
		CheckConstraint(
			"status IN ('pending', 'accepted', 'partially_accepted', 'rejected', 'cancelled')",
			name="ck_game_sheet_proposals_status",
		),
		# Решение существует ровно тогда, когда набор закрыт. Отмена при
		# начале сессии тоже ставит decided_at, но оставляет decided_by
		# пустым: решения мастера не было.
		CheckConstraint(
			"(status = 'pending' AND decided_at IS NULL)"
			" OR (status <> 'pending' AND decided_at IS NOT NULL)",
			name="ck_game_sheet_proposals_decision",
		),
		# Один неоткрытый набор на автора и лист: правки подаются набором,
		# а не потоком одиночных заявок.
		Index(
			"uq_game_sheet_proposals_pending",
			"game_id",
			"sheet_id",
			"author_id",
			unique=True,
			postgresql_where=text("status = 'pending'"),
		),
	)

	id: Mapped[UUID] = mapped_column(
		PG_UUID(as_uuid=True),
		primary_key=True,
		default=uuid4,
	)
	game_id: Mapped[UUID] = mapped_column(
		PG_UUID(as_uuid=True),
		ForeignKey("games.id", ondelete="CASCADE"),
		nullable=False,
		index=True,
	)
	sheet_id: Mapped[UUID] = mapped_column(
		PG_UUID(as_uuid=True),
		ForeignKey("character_sheets.id", ondelete="CASCADE"),
		nullable=False,
		index=True,
	)
	author_id: Mapped[UUID] = mapped_column(
		PG_UUID(as_uuid=True),
		ForeignKey("users.id", ondelete="CASCADE"),
		nullable=False,
		index=True,
	)
	status: Mapped[str] = mapped_column(
		String(20),
		nullable=False,
		server_default="pending",
	)
	message: Mapped[str | None] = mapped_column(
		Text,
		nullable=True,
	)
	#: Ревизия состояния листа, на которой посчитан предпросмотр. Принятие
	#: по устаревшей ревизии отклоняется: мастер мог бы применить набросок
	#: к уже изменённому состоянию.
	base_revision: Mapped[int] = mapped_column(
		Integer,
		nullable=False,
	)
	#: Предпросмотр, посчитанный сервером: текущие и предполагаемые значения
	#: атрибутов, производные значения до и после.
	preview_json: Mapped[dict] = mapped_column(
		JSONB(none_as_null=True),
		nullable=False,
	)
	decided_by: Mapped[UUID | None] = mapped_column(
		PG_UUID(as_uuid=True),
		ForeignKey("users.id", ondelete="SET NULL"),
		nullable=True,
		index=True,
	)
	decided_at: Mapped[datetime | None] = mapped_column(
		DateTime(timezone=True),
		nullable=True,
	)
	created_at: Mapped[datetime] = mapped_column(
		DateTime(timezone=True),
		server_default=text("now()"),
	)
	updated_at: Mapped[datetime] = mapped_column(
		DateTime(timezone=True),
		onupdate=text("now()"),
		server_default=text("now()"),
	)

	items: Mapped[list["GameSheetProposalItem"]] = relationship(
		"GameSheetProposalItem",
		back_populates="proposal",
		cascade="all, delete-orphan",
		lazy="selectin",
		order_by="GameSheetProposalItem.attribute_code",
	)

	def __repr__(self) -> str:
		return _identity_repr(self, label="GameSheetProposal")


class GameSheetProposalItem(Base):
	"""Одно изменение атрибута внутри набора (частичное принятие, ТЗ §6.1)."""

	__tablename__ = "game_sheet_proposal_items"
	__table_args__ = (
		CheckConstraint(
			"status IN ('pending', 'accepted', 'rejected')",
			name="ck_game_sheet_proposal_items_status",
		),
		# Одно изменение на атрибут в наборе: два разных значения одного
		# показателя мастер не смог бы принять по отдельности.
		Index(
			"uq_game_sheet_proposal_items_code",
			"proposal_id",
			"attribute_code",
			unique=True,
		),
	)

	id: Mapped[UUID] = mapped_column(
		PG_UUID(as_uuid=True),
		primary_key=True,
		default=uuid4,
	)
	proposal_id: Mapped[UUID] = mapped_column(
		PG_UUID(as_uuid=True),
		ForeignKey("game_sheet_proposals.id", ondelete="CASCADE"),
		nullable=False,
		index=True,
	)
	attribute_code: Mapped[str] = mapped_column(
		String(64),
		nullable=False,
	)
	#: Числовое значение показателя: исполнитель принимает только целые.
	proposed_value: Mapped[int] = mapped_column(
		Integer,
		nullable=False,
	)
	status: Mapped[str] = mapped_column(
		String(20),
		nullable=False,
		server_default="pending",
	)
	decided_at: Mapped[datetime | None] = mapped_column(
		DateTime(timezone=True),
		nullable=True,
	)
	created_at: Mapped[datetime] = mapped_column(
		DateTime(timezone=True),
		server_default=text("now()"),
	)

	proposal: Mapped["GameSheetProposal"] = relationship(
		"GameSheetProposal",
		back_populates="items",
	)

	def __repr__(self) -> str:
		return _identity_repr(self, label="GameSheetProposalItem")
