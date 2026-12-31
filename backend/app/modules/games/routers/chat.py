# backend/app/modules/games/routers/chat.py

"""HTTP-маршруты игрового чата: каналы и сообщения.

Доступ проверяется общим слоем game_state_access. Удаление сообщения
помечает его скрытым для игроков (deleted_for_players) и очищает текст:
мастер и автор сохраняют возможность видеть факт сообщения в журнале.
Своё удаление автора и модерационное удаление мастера различаются видом
решения (deletion_kind) и исполнителем (deleted_by_id). Закрытая сессия
остаётся доступной только для чтения: все write-маршруты, включая каналы,
требуют активной сессии.

Все write-маршруты завершаются через write_operation: проверка результата
до commit и ожидание фиксации.
"""

from __future__ import annotations

from collections.abc import Awaitable
from datetime import datetime, timezone
from typing import Any
from uuid import UUID

from fastapi import APIRouter, Query, Response
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import lazyload

from backend.app.modules.catalog.models.worldbuilding import NPC as CatalogNPC
from backend.app.modules.games import errors
from backend.app.modules.games.dependencies import (
    ActorId,
    OperationSession,
    WRITE_DEPENDENCIES,
    write_operation,
)
from backend.app.modules.games.models.communication import (
    DELETION_KIND_AUTHOR,
    DELETION_KIND_MODERATION,
    Chat as ChatModel,
    Message as MessageModel,
)
from backend.app.modules.games.models.lobby import DiceRoll
from backend.app.modules.games.schemas.chat import ChatCreate, ChatRead, MessageCreate, MessageEdit, MessageRead
from backend.app.modules.games.services import game_state_access as access
from backend.app.modules.games.services.event_bus import event_bus
from backend.app.web.exception_handlers import GameErrorRoute


router = APIRouter(prefix="/sessions", tags=["chat"], route_class=GameErrorRoute)


async def _channel_result(session: AsyncSession, operation: Awaitable[Any]) -> ChatRead:
    channel = await operation
    await session.refresh(channel, attribute_names=["created_at", "updated_at"])
    return ChatRead.model_validate(channel)


async def _message_result(session: AsyncSession, operation: Awaitable[Any]) -> MessageRead:
    message = await operation
    await session.refresh(message, attribute_names=["created_at", "edited_at"])
    return MessageRead.model_validate(message)


async def _get_channel(session: AsyncSession, session_id: UUID, chat_id: UUID) -> ChatModel:
    channel = (
        await session.execute(
            select(ChatModel)
            .where(ChatModel.id == chat_id, ChatModel.session_id == session_id)
            .options(lazyload("*"))
        )
    ).scalar_one_or_none()

    if channel is None:
        raise errors.GameNotFound("Канал чата не найден")

    return channel


async def _get_message(session: AsyncSession, chat_id: UUID, message_id: UUID) -> MessageModel:
    message = (
        await session.execute(
            select(MessageModel)
            .where(MessageModel.id == message_id, MessageModel.chat_id == chat_id)
            .options(lazyload("*"))
        )
    ).scalar_one_or_none()

    if message is None:
        raise errors.GameNotFound("Сообщение не найдено")

    return message


def _require_channel_access(channel: ChatModel, is_master: bool) -> None:
    """Приватные и сценические каналы доступны только мастеру."""
    if not is_master and not channel.is_global:
        raise errors.GameAccessDenied("Доступ к этому каналу только у мастера")


# --------------------------------------------------------------------------- #
#  Каналы
# --------------------------------------------------------------------------- #


@router.post("/{session_id}/chats", response_model=ChatRead, status_code=201,
             operation_id="createChatChannel", dependencies=WRITE_DEPENDENCIES)
async def create_chat_channel(session_id: UUID, data: ChatCreate, actor_id: ActorId,
                              session: OperationSession) -> ChatRead:
    await access.get_session_context(session, session_id, actor_id, write=True, master_only=True,
                                     require_active=True)

    channel = ChatModel(
        session_id=session_id,
        name=data.name,
        chat_type=data.chat_type,
        is_global=data.is_global,
    )

    return await write_operation(
        session,
        _channel_result(session, _added(session, channel)),
    )


async def _added(session: AsyncSession, instance: Any) -> Any:
    """Добавить объект и получить его обратно после flush."""
    session.add(instance)
    await session.flush()
    return instance


@router.get("/{session_id}/chats", response_model=list[ChatRead], operation_id="listChatChannels")
async def list_chat_channels(session_id: UUID, actor_id: ActorId, session: OperationSession) -> list[ChatRead]:
    context = await access.get_session_context(session, session_id, actor_id)

    statement = select(ChatModel).where(ChatModel.session_id == session_id)

    if not context.is_master:
        statement = statement.where(ChatModel.is_global.is_(True))

    channels = (
        await session.execute(statement.order_by(ChatModel.created_at))
    ).scalars().all()

    return [ChatRead.model_validate(channel) for channel in channels]


@router.delete("/{session_id}/chats/{chat_id}", status_code=204,
               operation_id="deleteChatChannel", dependencies=WRITE_DEPENDENCIES)
async def delete_chat_channel(session_id: UUID, chat_id: UUID, actor_id: ActorId,
                              session: OperationSession) -> Response:
    # Закрытая сессия остаётся доступной только для чтения: удаление канала
    # запрещено и после её завершения (ТЗ §14.2, ПР-50).
    await access.get_session_context(session, session_id, actor_id, write=True, master_only=True,
                                     require_active=True)
    channel = await _get_channel(session, session_id, chat_id)

    async def _remove() -> None:
        await session.delete(channel)
        await session.flush()

    await write_operation(session, _remove())
    return Response(status_code=204)


# --------------------------------------------------------------------------- #
#  Сообщения
# --------------------------------------------------------------------------- #


@router.post("/{session_id}/chats/{chat_id}/messages", response_model=MessageRead, status_code=201,
             operation_id="postMessage", dependencies=WRITE_DEPENDENCIES)
async def post_message(session_id: UUID, chat_id: UUID, data: MessageCreate, actor_id: ActorId,
                       session: OperationSession) -> MessageRead:
    context = await access.get_session_context(session, session_id, actor_id, write=True,
                                               require_active=True)
    channel = await _get_channel(session, session_id, chat_id)
    _require_channel_access(channel, context.is_master)

    if data.is_from_npc and not context.is_master:
        raise errors.GameAccessDenied("От имени NPC могут писать только мастера")

    npc_id = data.npc_id if data.is_from_npc else None

    if npc_id is not None:
        npc = (
            await session.execute(
                select(CatalogNPC)
                .where(CatalogNPC.id == npc_id, CatalogNPC.is_active.is_(True))
                .options(lazyload("*"))
            )
        ).scalar_one_or_none()

        if npc is None:
            raise errors.GameNotFound("Указанный NPC не найден или неактивен")

    if data.dice_roll_id is not None:
        roll = (
            await session.execute(
                select(DiceRoll)
                .where(DiceRoll.id == data.dice_roll_id)
                .options(lazyload("*"))
            )
        ).scalar_one_or_none()

        if roll is None or roll.session_id != session_id:
            raise errors.GameNotFound("Указанный бросок не найден в этой сессии")

    message = MessageModel(
        chat_id=chat_id,
        sender_id=None if data.is_from_npc else actor_id,
        npc_id=npc_id,
        content=data.content,
        dice_roll_id=data.dice_roll_id,
    )

    result = await write_operation(
        session,
        _message_result(session, _added(session, message)),
    )

    # Publish event to game session subscribers.
    await event_bus.publish(
        context.game.id,
        "chat.message_created",
        {
            "chat_id": str(chat_id),
            "message": result.model_dump(mode="json"),
        },
    )

    return result


@router.get("/{session_id}/chats/{chat_id}/messages", response_model=list[MessageRead],
            operation_id="listChatMessages")
async def list_chat_messages(session_id: UUID, chat_id: UUID, actor_id: ActorId, session: OperationSession,
                             limit: int = Query(default=100, ge=1, le=500),
                             offset: int = Query(default=0, ge=0, le=1_000_000)) -> list[MessageRead]:
    context = await access.get_session_context(session, session_id, actor_id)
    channel = await _get_channel(session, session_id, chat_id)
    _require_channel_access(channel, context.is_master)

    statement = (
        select(MessageModel)
        .where(MessageModel.chat_id == chat_id)
        .order_by(MessageModel.created_at)
        .offset(offset)
        .limit(limit)
    )

    messages = (await session.execute(statement)).scalars().all()

    visible: list[MessageRead] = []

    for message in messages:
        if message.deleted_for_players and not context.is_master and message.sender_id != actor_id:
            continue

        visible.append(MessageRead.model_validate(message))

    return visible


@router.patch("/{session_id}/chats/{chat_id}/messages/{message_id}", response_model=MessageRead,
              operation_id="editMessage", dependencies=WRITE_DEPENDENCIES)
async def edit_message(session_id: UUID, chat_id: UUID, message_id: UUID, data: MessageEdit,
                       actor_id: ActorId, session: OperationSession) -> MessageRead:
    context = await access.get_session_context(session, session_id, actor_id, write=True,
                                               require_active=True)
    channel = await _get_channel(session, session_id, chat_id)
    _require_channel_access(channel, context.is_master)
    message = await _get_message(session, chat_id, message_id)

    if message.sender_id != actor_id and not context.is_master:
        raise errors.GameAccessDenied("Нет прав на редактирование этого сообщения")

    message.content = data.content
    message.edited_at = datetime.now(timezone.utc)

    return await write_operation(
        session,
        _message_result(session, _flush_and_return(session, message)),
    )


@router.delete("/{session_id}/chats/{chat_id}/messages/{message_id}", status_code=204,
               operation_id="deleteMessage", dependencies=WRITE_DEPENDENCIES)
async def delete_message(session_id: UUID, chat_id: UUID, message_id: UUID, actor_id: ActorId,
                         session: OperationSession) -> Response:
    context = await access.get_session_context(session, session_id, actor_id, write=True,
                                               require_active=True)
    channel = await _get_channel(session, session_id, chat_id)
    _require_channel_access(channel, context.is_master)
    message = await _get_message(session, chat_id, message_id)

    if message.sender_id != actor_id and not context.is_master:
        raise errors.GameAccessDenied("Нет прав на удаление этого сообщения")

    # Своё удаление автора и модерационное удаление мастера различаются видом
    # решения и исполнителем (ТЗ §14.2): аудит административного удаления
    # не должен выглядеть как отзыв реплики её автором.
    is_own_removal = message.sender_id == actor_id
    message.deleted_for_players = True
    message.content = ""
    message.deleted_by_id = actor_id
    message.deletion_kind = DELETION_KIND_AUTHOR if is_own_removal else DELETION_KIND_MODERATION

    await write_operation(session, _flush_only(session))
    return Response(status_code=204)


async def _flush_only(session: AsyncSession) -> None:
    await session.flush()


async def _flush_and_return(session: AsyncSession, instance: Any) -> Any:
    await session.flush()
    return instance
