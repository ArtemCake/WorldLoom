# backend/app/modules/games/models/lobby.py

"""ORM-модели игрового лобби и состояния игровой встречи.

Описание таблиц перенесено из старого Gameplay/lobby.py.
Импорт модуля не загружает настройки и не открывает соединения.
"""

from __future__ import annotations
from datetime import datetime, timezone
from uuid import UUID, uuid4
from sqlalchemy import (Boolean, CheckConstraint, DateTime, ForeignKey, ForeignKeyConstraint, Index, Integer, String, Text, inspect, text)
from sqlalchemy.dialects.postgresql import ARRAY, JSONB, UUID as PG_UUID
from sqlalchemy.orm import Mapped, mapped_column, relationship
from backend.app.infrastructure.database.base import Base


def _identity_repr(instance: object, *, label: str, field: str = "id") -> str:
	"""Сформировать представление без загрузки ORM-атрибутов.

	Применяется только к несекретным идентификаторам.
	Для Invite не используется: его первичный ключ — токен.
	"""
	state = inspect(instance)
	identifier = (
		state.identity[0]
		if state.identity is not None
		else state.dict.get(field)
	)
	return f"<{label}({field}={identifier!r})>"

class Game(Base):
	"""Игра или кампания с выбранной игровой системой."""

	__tablename__ = "games"
	__table_args__ = (
		ForeignKeyConstraint(
			["system_id", "rules_version_id"],
			[
				"game_system_mechanic_versions.system_id",
				"game_system_mechanic_versions.id",
			],
			name="fk_games_rules_version_same_system",
			ondelete="RESTRICT",
		),
	)

	id: Mapped[UUID] = mapped_column(
		PG_UUID(as_uuid=True),
		primary_key=True,
		default=uuid4,
	)
	master_id: Mapped[UUID | None] = mapped_column(
		PG_UUID(as_uuid=True),
		ForeignKey("users.id", ondelete="SET NULL"),
		nullable=True,
		index=True,
	)
	system_id: Mapped[UUID] = mapped_column(
		PG_UUID(as_uuid=True),
		ForeignKey("game_systems.id", ondelete="CASCADE"),
		nullable=False,
		index=True,
	)
	rules_version_id: Mapped[UUID | None] = mapped_column(
		PG_UUID(as_uuid=True),
		nullable=True,
		index=True,
	)
	# Мир игры: необязателен (ваншот может не иметь мира) и независим от формата.
	world_id: Mapped[UUID | None] = mapped_column(
		PG_UUID(as_uuid=True),
		ForeignKey("worlds.id", ondelete="RESTRICT"),
		nullable=True,
		index=True,
	)
	title: Mapped[str] = mapped_column(
		String(255),
		nullable=False,
	)
	description: Mapped[str | None] = mapped_column(
		Text,
		nullable=True,
	)
	status: Mapped[str] = mapped_column(
		String(20),
		nullable=False,
		server_default="draft",
	)
	#: Формат игры независим от наличия мира (ТЗ §5): ваншот может не иметь мира.
	campaign_format: Mapped[str] = mapped_column(
		String(20),
		nullable=False,
		server_default="campaign",
	)
	privacy_level: Mapped[str] = mapped_column(
		String(20),
		nullable=False,
		server_default="private",
	)
	voice_chat_config: Mapped[dict | None] = mapped_column(
		JSONB,
		nullable=True,
		server_default="{}",
	)
	is_homebrew_allowed: Mapped[bool] = mapped_column(
		Boolean,
		default=True,
		nullable=False,
	)
	maps_storage_folder: Mapped[str | None] = mapped_column(
		String(160),
		nullable=True,
	)
	next_map_number: Mapped[int] = mapped_column(
		Integer,
		nullable=False,
		default=1,
		server_default="1",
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
	master: Mapped["User | None"] = relationship(
		"User",
		back_populates="created_games",
	)
	system: Mapped["GameSystem"] = relationship(
		"GameSystem",
		foreign_keys=[system_id],
	)
	rules_version: Mapped["GameSystemMechanicVersion | None"] = relationship(
		"GameSystemMechanicVersion",
		foreign_keys=[rules_version_id],
		lazy="raise",
	)
	party: Mapped[list["Party"]] = relationship(
		"Party",
		back_populates="game",
		cascade="all, delete-orphan",
	)
	invites: Mapped[list["Invite"]] = relationship(
		"Invite",
		back_populates="game",
		cascade="all, delete-orphan",
	)
	join_requests: Mapped[list["GameJoinRequest"]] = relationship(
		"GameJoinRequest",
		back_populates="game",
		cascade="all, delete-orphan",
	)
	master_transfers: Mapped[list["MasterTransfer"]] = relationship(
		"MasterTransfer",
		foreign_keys="MasterTransfer.game_id",
		cascade="all, delete-orphan",
	)
	object_controls: Mapped[list["GameObjectControl"]] = relationship(
		"GameObjectControl",
		foreign_keys="GameObjectControl.game_id",
		back_populates="game",
		cascade="all, delete-orphan",
	)
	sessions: Mapped[list["Session"]] = relationship(
		"Session",
		back_populates="game",
		cascade="all, delete-orphan",
	)
	campaign_maps: Mapped[list["CampaignMap"]] = relationship(
		"CampaignMap",
		back_populates="game",
		cascade="all, delete-orphan",
	)
	character_sheets: Mapped[list["CharacterSheet"]] = relationship(
		"CharacterSheet",
		back_populates="game",
		cascade="all, delete-orphan",
		passive_deletes=True,
		lazy="selectin",
	)
	scenes: Mapped[list["GameScene"]] = relationship(
		"GameScene", back_populates="game", cascade="all, delete-orphan",
	)

	def __repr__(self) -> str:
		return _identity_repr(self, label="Game")

class Party(Base):
	"""Участие пользователя в игре."""

	__tablename__ = "party"

	id: Mapped[UUID] = mapped_column(
		PG_UUID(as_uuid=True),
		primary_key=True,
		default=uuid4,
		index=True,
	)
	game_id: Mapped[UUID] = mapped_column(
		PG_UUID(as_uuid=True),
		ForeignKey("games.id", ondelete="CASCADE"),
		nullable=False,
		index=True,
	)
	user_id: Mapped[UUID] = mapped_column(
		PG_UUID(as_uuid=True),
		ForeignKey("users.id", ondelete="CASCADE"),
		nullable=False,
		index=True,
	)
	joined_at: Mapped[datetime] = mapped_column(
		DateTime(timezone=True),
		server_default=text("now()"),
	)
	role_in_game: Mapped[str] = mapped_column(
		String(20),
		nullable=False,
		server_default="player",
	)
	is_active: Mapped[bool] = mapped_column(
		Boolean,
		default=True,
		nullable=False,
	)
	notification_settings: Mapped[dict | None] = mapped_column(
		JSONB,
		nullable=True,
		server_default="{}",
	)

	game: Mapped["Game"] = relationship(
		"Game",
		back_populates="party",
	)
	user: Mapped["User"] = relationship("User")
	character_sheets: Mapped[list["CharacterSheet"]] = relationship(
		"CharacterSheet",
		back_populates="party",
		cascade="save-update, merge",
		passive_deletes=True,
		lazy="selectin",
	)
	dice_rolls: Mapped[list["DiceRoll"]] = relationship(
		"DiceRoll",
		back_populates="party",
		cascade="save-update, merge",
		passive_deletes=True,
		lazy="selectin",
	)

	def __repr__(self) -> str:
		return _identity_repr(self, label="Party")

class Invite(Base):
	"""Приглашение с ограничением по времени и числу использований."""

	__tablename__ = "invites"

	token: Mapped[str] = mapped_column(
		String(64),
		primary_key=True,
		nullable=False,
	)
	game_id: Mapped[UUID] = mapped_column(
		PG_UUID(as_uuid=True),
		ForeignKey("games.id", ondelete="CASCADE"),
		nullable=False,
		index=True,
	)
	creator_id: Mapped[UUID | None] = mapped_column(
		PG_UUID(as_uuid=True),
		ForeignKey("users.id", ondelete="SET NULL"),
		nullable=True,
		index=True,
	)
	claimed_by: Mapped[UUID | None] = mapped_column(
		PG_UUID(as_uuid=True),
		ForeignKey("users.id", ondelete="SET NULL"),
		nullable=True,
		index=True,
	)
	expires_at: Mapped[datetime] = mapped_column(
		DateTime(timezone=True),
		nullable=False,
	)
	uses_limit: Mapped[int] = mapped_column(
		Integer,
		nullable=False,
		server_default="1",
	)
	uses_current: Mapped[int] = mapped_column(
		Integer,
		nullable=False,
		server_default="0",
	)
	message: Mapped[str | None] = mapped_column(
		Text,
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

	game: Mapped["Game"] = relationship(
		"Game",
		back_populates="invites",
	)
	creator: Mapped["User | None"] = relationship(
		"User",
		foreign_keys=[creator_id],
	)
	claimer: Mapped["User | None"] = relationship(
		"User",
		foreign_keys=[claimed_by],
	)

	def __repr__(self) -> str:
                """╨Э╨╡ ╤А╨░╤Б╨║╤А╤Л╨▓╨░╤В╤М ╤В╨╛╨║╨╡╨╜, ╨▓╨║╨╗╤О╤З╨░╤П ╨┐╨╡╤А╨▓╨╕╤З╨╜╤Л╨╣ ╨║╨╗╤О╤З ╨╕╨╖ ORM."""
                return "<Invite(token=<hidden>)>"

class GameJoinRequest(Base):
	"""Заявка на вступление, которую подтверждает мастер (ТЗ §5).

	Заявка отличается от приглашения направлением: её создаёт игрок, а
	решение принимает мастер. Принятое приглашение даёт вступление сразу,
	публичная заявка — только после подтверждения мастером. Допуск
	персонажа остаётся отдельной операцией и здесь не выполняется.
	"""

	__tablename__ = "game_join_requests"
	__table_args__ = (
		CheckConstraint(
			"status IN ('pending', 'accepted', 'rejected', 'cancelled')",
			name="ck_game_join_requests_status",
		),
		# Решение существует ровно тогда, когда заявка закрыта: «pending»
		# не может иметь автора решения, закрытая — обязана иметь дату.
		CheckConstraint(
			"(status = 'pending' AND decided_at IS NULL)"
			" OR (status <> 'pending' AND decided_at IS NOT NULL)",
			name="ck_game_join_requests_decision",
		),
		# Одна неотменённая заявка на пару игрок и игра: повтор нажатия
		# не плодит дубликаты, которые мастер решал бы по отдельности.
		Index(
			"uq_game_join_requests_pending",
			"game_id",
			"user_id",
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
	user_id: Mapped[UUID] = mapped_column(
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

	game: Mapped["Game"] = relationship(
		"Game",
		back_populates="join_requests",
	)
	applicant: Mapped["User"] = relationship(
		"User",
		foreign_keys=[user_id],
	)
	decider: Mapped["User | None"] = relationship(
		"User",
		foreign_keys=[decided_by],
	)

	def __repr__(self) -> str:
		return _identity_repr(self, label="GameJoinRequest")

class MasterTransfer(Base):
	"""Предложение передать мастерство, требующее согласия получателя (ТЗ §6.1).

	ТЗ: «У игры ровно один действующий мастер. Передача роли — после
	согласия нового мастера». Поэтому передача — двухшаговая операция:
	текущий мастер предлагает, получатель подтверждает. Предложение
	ограничено сроком: истёкшее согласие не закрепляет мастерство задним
	числом.
	"""

	__tablename__ = "game_master_transfers"
	__table_args__ = (
		CheckConstraint(
			"status IN ('pending', 'accepted', 'rejected', 'cancelled', 'expired')",
			name="ck_game_master_transfers_status",
		),
		# Нельзя предложить мастерство самому себе: это не передача.
		CheckConstraint(
			"from_user_id <> to_user_id",
			name="ck_game_master_transfers_not_self",
		),
		# Решение существует ровно тогда, когда предложение закрыто.
		CheckConstraint(
			"(status = 'pending' AND decided_at IS NULL)"
			" OR (status <> 'pending' AND decided_at IS NOT NULL)",
			name="ck_game_master_transfers_decision",
		),
		# Одно неоткрытое предложение на игру: у игры ровно один мастер,
		# два висящих предложения дали бы двух претендентов.
		Index(
			"uq_game_master_transfers_pending",
			"game_id",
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
	from_user_id: Mapped[UUID] = mapped_column(
		PG_UUID(as_uuid=True),
		ForeignKey("users.id", ondelete="CASCADE"),
		nullable=False,
		index=True,
	)
	to_user_id: Mapped[UUID] = mapped_column(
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
	expires_at: Mapped[datetime] = mapped_column(
		DateTime(timezone=True),
		nullable=False,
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

	game: Mapped["Game"] = relationship(
		"Game",
		foreign_keys=[game_id],
		back_populates="master_transfers",
	)
	from_user: Mapped["User"] = relationship(
		"User",
		foreign_keys=[from_user_id],
	)
	to_user: Mapped["User"] = relationship(
		"User",
		foreign_keys=[to_user_id],
	)

	def __repr__(self) -> str:
		return _identity_repr(self, label="MasterTransfer")

class GameObjectControl(Base):
	"""Временное управление персонажем или НПС, выданное мастером (ТЗ §6.2).

	ТЗ: «Мастер управляет любым персонажем и может временно передать
	персонажа или НПС другому игроку, назначить срок и отозвать доступ.
	У одного персонажа одновременно один управляющий игрок; один игрок
	может управлять несколькими объектами».

	Объект — строка character_sheets: ею одинаково описываются персонажи
	игроков и НПС игры. Выдача не меняет владельца: после истечения срока
	или отзыва действуют обычные правила доступа.
	"""

	__tablename__ = "game_object_controls"
	__table_args__ = (
		CheckConstraint(
			"status IN ('active', 'revoked', 'expired')",
			name="ck_game_object_controls_status",
		),
		# Закрытая выдача обязательно имеет отметку окончания.
		CheckConstraint(
			"(status = 'active' AND ended_at IS NULL)"
			" OR (status <> 'active' AND ended_at IS NOT NULL)",
			name="ck_game_object_controls_closure",
		),
		# У объекта ровно один действующий управляющий. Просроченные
		# выдачи закрываются в той же транзакции, что и новая выдача.
		Index(
			"uq_game_object_controls_active_sheet",
			"sheet_id",
			unique=True,
			postgresql_where=text("status = 'active'"),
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
	granted_by_id: Mapped[UUID] = mapped_column(
		PG_UUID(as_uuid=True),
		ForeignKey("users.id", ondelete="CASCADE"),
		nullable=False,
		index=True,
	)
	controller_id: Mapped[UUID] = mapped_column(
		PG_UUID(as_uuid=True),
		ForeignKey("users.id", ondelete="CASCADE"),
		nullable=False,
		index=True,
	)
	status: Mapped[str] = mapped_column(
		String(20),
		nullable=False,
		server_default="active",
	)
	expires_at: Mapped[datetime] = mapped_column(
		DateTime(timezone=True),
		nullable=False,
	)
	ended_at: Mapped[datetime | None] = mapped_column(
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

	game: Mapped["Game"] = relationship(
		"Game",
		foreign_keys=[game_id],
		back_populates="object_controls",
	)
	granted_by: Mapped["User"] = relationship(
		"User",
		foreign_keys=[granted_by_id],
	)
	controller: Mapped["User"] = relationship(
		"User",
		foreign_keys=[controller_id],
	)

	def __repr__(self) -> str:
		return _identity_repr(self, label="GameObjectControl")

class Session(Base):
	"""Отдельная игровая встреча внутри кампании."""

	__tablename__ = "sessions"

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
	title: Mapped[str | None] = mapped_column(
		String(255),
		nullable=True,
	)
	summary_log: Mapped[str | None] = mapped_column(
		Text,
		nullable=True,
	)
	start_time: Mapped[datetime] = mapped_column(
		DateTime(timezone=True),
		server_default=text("now()"),
	)
	end_time: Mapped[datetime | None] = mapped_column(
		DateTime(timezone=True),
		nullable=True,
	)
	is_active: Mapped[bool] = mapped_column(
		Boolean,
		default=True,
		nullable=False,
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

	game: Mapped["Game"] = relationship(
		"Game",
		back_populates="sessions",
	)
	initiative: Mapped["InitiativeTracker | None"] = relationship(
		"InitiativeTracker",
		uselist=False,
		back_populates="session",
		cascade="all, delete-orphan",
	)
	chats: Mapped[list["Chat"]] = relationship(
		"Chat",
		back_populates="session",
		cascade="all, delete-orphan",
	)
	tokens: Mapped[list["Token"]] = relationship(
		"Token",
		back_populates="session",
		cascade="all, delete-orphan",
	)
	maps: Mapped[list["CampaignMap"]] = relationship(
		"CampaignMap",
		back_populates="session",
		cascade="save-update, merge",
		passive_deletes=True,
	)
	scenes: Mapped[list["GameScene"]] = relationship(
		"GameScene", back_populates="session", cascade="save-update, merge",
	)
	dice_rolls: Mapped[list["DiceRoll"]] = relationship(
		"DiceRoll",
		back_populates="session",
		cascade="save-update, merge",
		passive_deletes=True,
	)

	def __repr__(self) -> str:
		return _identity_repr(self, label="Session")

class InitiativeTracker(Base):
	"""Состояние очереди ходов одной игровой встречи."""

	__tablename__ = "initiative_tracker"
	__table_args__ = (
		CheckConstraint(
			"order_mode IN ('sequential', 'grouped', 'simultaneous')",
			name="ck_initiative_tracker_order_mode",
		),
		CheckConstraint(
			"round_duration_seconds IS NULL "
			"OR (round_duration_seconds > 0 AND round_duration_seconds <= 86400)",
			name="ck_initiative_tracker_round_duration",
		),
	)

	session_id: Mapped[UUID] = mapped_column(
		PG_UUID(as_uuid=True),
		ForeignKey("sessions.id", ondelete="CASCADE"),
		primary_key=True,
	)
	turn_order_json: Mapped[list[dict]] = mapped_column(
		JSONB,
		nullable=False,
		server_default="[]",
	)
	#: Тип боевого порядка (ТЗ §6.4): последовательные ходы, групповые фазы
	#: или одновременные заявки. В групповом режиме участники одной группы
	#: действуют в одном окне, в одновременном — все участники раунда.
	order_mode: Mapped[str] = mapped_column(
		String(20),
		default="sequential",
		nullable=False,
		server_default="sequential",
	)
	current_index: Mapped[int] = mapped_column(
		Integer,
		default=0,
		nullable=False,
	)
	round_number: Mapped[int] = mapped_column(
		Integer,
		default=1,
		nullable=False,
	)
	#: Длительность раунда в секундах игрового времени (ТЗ §6.4): задаётся
	#: правилами этой игры, а не одной константой для всех, и мастер может
	#: скорректировать срок вручную. `None` — длительность не задана.
	round_duration_seconds: Mapped[int | None] = mapped_column(
		Integer,
		nullable=True,
	)
	is_active: Mapped[bool] = mapped_column(
		Boolean,
		default=True,
		nullable=False,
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

	session: Mapped["Session"] = relationship(
		"Session",
		back_populates="initiative",
	)

	def __repr__(self) -> str:
		return _identity_repr(
			self,
			label="InitiativeTracker",
			field="session_id",
		)

class DiceRoll(Base):
	"""Сохранённый результат броска кубиков.

	ТЗ §6.3: «Повтор доставки не является новым действием или перебросом».
	Ключ запроса делает повторный вызов с тем же ключом возвратом исхода,
	а не вторым броском.
	"""

	__tablename__ = "dice_rolls"
	__table_args__ = (
		# Один результат на ключ запроса в пределах сессии и автора.
		# NULL-ключ не участвует: обычные броски остаются без ограничений.
		Index(
			"uq_dice_rolls_request",
			"session_id",
			"roller_id",
			"request_id",
			unique=True,
			postgresql_where=text("request_id IS NOT NULL"),
		),
	)

	id: Mapped[UUID] = mapped_column(
		PG_UUID(as_uuid=True),
		primary_key=True,
		default=uuid4,
	)
	request_id: Mapped[UUID | None] = mapped_column(
		PG_UUID(as_uuid=True),
		nullable=True,
		index=True,
	)
	session_id: Mapped[UUID | None] = mapped_column(
		PG_UUID(as_uuid=True),
		ForeignKey("sessions.id", ondelete="SET NULL"),
		nullable=True,
		index=True,
	)
	roller_id: Mapped[UUID | None] = mapped_column(
		PG_UUID(as_uuid=True),
		ForeignKey("users.id", ondelete="SET NULL"),
		nullable=True,
		index=True,
	)
	npc_id: Mapped[UUID | None] = mapped_column(
		PG_UUID(as_uuid=True),
		ForeignKey("npcs.id", ondelete="SET NULL"),
		nullable=True,
		index=True,
	)
	party_id: Mapped[UUID | None] = mapped_column(
		PG_UUID(as_uuid=True),
		ForeignKey("party.id", ondelete="SET NULL"),
		nullable=True,
		index=True,
	)
	formula: Mapped[str] = mapped_column(
		String(100),
		nullable=False,
	)
	result_total: Mapped[int] = mapped_column(
		Integer,
		nullable=False,
	)
	individual_results: Mapped[list[int]] = mapped_column(
		ARRAY(Integer),
		nullable=False,
	)
	advantage: Mapped[str | None] = mapped_column(
		String(10),
		nullable=True,
	)
	is_gm_hidden: Mapped[bool] = mapped_column(
		Boolean,
		default=False,
		nullable=False,
	)
	context_type: Mapped[str | None] = mapped_column(
		String(50),
		nullable=True,
	)
	context_target_id: Mapped[UUID | None] = mapped_column(
		PG_UUID(as_uuid=True),
		nullable=True,
	)
	created_at: Mapped[datetime] = mapped_column(
		DateTime(timezone=True),
		server_default=text("now()"),
	)

	session: Mapped["Session | None"] = relationship(
		"Session",
		back_populates="dice_rolls",
	)
	roller: Mapped["User | None"] = relationship(
		"User",
		back_populates="dice_rolls",
	)
	npc: Mapped["NPC | None"] = relationship(
		"NPC",
		back_populates="dice_rolls",
	)
	party: Mapped["Party | None"] = relationship(
		"Party",
		back_populates="dice_rolls",
	)
	def __repr__(self) -> str:
		return _identity_repr(self, label="DiceRoll")

class GameDeletionJob(Base):
	"""Данные для повторяемой очистки файлов удалённой игры.

	Внешнего ключа на games намеренно нет.
	"""

	__tablename__ = "game_deletion_jobs"

	game_id: Mapped[UUID] = mapped_column(
		PG_UUID(as_uuid=True),
		primary_key=True,
	)
	master_id: Mapped[UUID] = mapped_column(
		PG_UUID(as_uuid=True),
		nullable=False,
		index=True,
	)
	cleanup_plan: Mapped[dict] = mapped_column(
		JSONB,
		nullable=False,
	)
	cleanup_complete: Mapped[bool] = mapped_column(
		Boolean,
		nullable=False,
		default=False,
		server_default=text("false"),
		index=True,
	)
	created_at: Mapped[datetime] = mapped_column(
		DateTime(timezone=True),
		nullable=False,
		server_default=text("now()"),
	)

	def __repr__(self) -> str:
		return _identity_repr(
			self,
			label="GameDeletionJob",
			field="game_id",
		)