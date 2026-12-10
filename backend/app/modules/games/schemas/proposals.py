# backend/app/modules/games/schemas/proposals.py

"""Схемы межсессионных предложений изменений листа (ТЗ §6.1, ПР-12)."""

from __future__ import annotations

from datetime import datetime
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, field_validator

from backend.app.modules.game_systems.schemas.game_rules import SheetStateChanges


#: Состояния набора: pending до решения, дальше — итог решения мастера или отмена.
ProposalStatus = Literal["pending", "accepted", "partially_accepted", "rejected", "cancelled"]
ProposalItemStatus = Literal["pending", "accepted", "rejected"]


class ProposalCreate(BaseModel):
	"""Набор изменений на согласование с предпросмотром.

	`expected_revision` необязателен: сервер всё равно считает предпросмотр
	на текущем состоянии, но клиент может зафиксировать ревизию, которую
	показывал игроку, чтобы не принять устаревший набор.
	"""

	changes: SheetStateChanges
	message: str | None = Field(default=None, max_length=500)
	expected_revision: int | None = Field(default=None, ge=1)

	@field_validator("message", mode="before")
	@classmethod
	def normalize_message(cls, value: object) -> object:
		if isinstance(value, str):
			value = value.strip()

		return value or None


class ProposalDecision(BaseModel):
	"""Частичное или полное решение мастера.

	`accepted_attributes` — коды принятых показателей. Пустой список
	отклоняет набор целиком, полный список принимает целиком.
	"""

	accepted_attributes: list[str] = Field(default_factory=list, max_length=512)

	@field_validator("accepted_attributes")
	@classmethod
	def reject_duplicates(cls, value: list[str]) -> list[str]:
		if len(set(value)) != len(value):
			raise ValueError("Показатели не должны повторяться")

		return value


class ProposalItemRead(BaseModel):
	model_config = ConfigDict(from_attributes=True)

	id: UUID
	attribute_code: str
	proposed_value: int
	status: ProposalItemStatus
	decided_at: datetime | None


class ProposalPreviewItem(BaseModel):
	code: str
	current: int
	proposed: int


class ProposalPreview(BaseModel):
	"""Предпросмотр набора: значения до/после и производные до/после."""

	base_revision: int
	attributes: list[ProposalPreviewItem]
	derived_before: dict[str, int]
	derived_after: dict[str, int]


class ProposalRead(BaseModel):
	model_config = ConfigDict(from_attributes=True)

	id: UUID
	game_id: UUID
	sheet_id: UUID
	author_id: UUID
	status: ProposalStatus
	message: str | None
	base_revision: int
	preview: ProposalPreview
	decided_by: UUID | None
	decided_at: datetime | None
	created_at: datetime
	items: list[ProposalItemRead]

	@classmethod
	def from_model(cls, proposal) -> "ProposalRead":
		"""Собрать представление: preview_json — в схему предпросмотра."""
		return cls(
			id=proposal.id,
			game_id=proposal.game_id,
			sheet_id=proposal.sheet_id,
			author_id=proposal.author_id,
			status=proposal.status,
			message=proposal.message,
			base_revision=proposal.base_revision,
			preview=ProposalPreview.model_validate(proposal.preview_json),
			decided_by=proposal.decided_by,
			decided_at=proposal.decided_at,
			created_at=proposal.created_at,
			items=[ProposalItemRead.model_validate(item) for item in proposal.items],
		)
