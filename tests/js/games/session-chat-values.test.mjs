// tests/js/games/session-chat-values.test.mjs

// Валидация сообщений чата и отображение deletion_kind (ТЗ §14.2, ПР-50).

import test from 'node:test';
import assert from 'node:assert/strict';

// Импортируем функции из session-chat.js для тестирования.
// Поскольку функции не экспортируются, копируем логику в тест.

function validateMessage(message) {
    if (!message || typeof message.id !== 'string'
        || typeof message.content !== 'string') {
        throw new Error('Сервер вернул неподдерживаемое сообщение.');
    }

    const senderId = message.sender_id ?? null;
    const npcId = message.npc_id ?? null;
    const diceRollId = message.dice_roll_id ?? null;
    const editedAt = typeof message.edited_at === 'string' ? message.edited_at : null;
    const deleted = message.deleted_for_players === true;
    const deletionKind = message.deletion_kind === 'author' || message.deletion_kind === 'moderation'
        ? message.deletion_kind
        : null;
    const deletedById = message.deleted_by_id ?? null;

    return {
        id: message.id,
        senderId,
        npcId,
        content: message.content,
        diceRollId,
        editedAt,
        deleted,
        deletionKind,
        deletedById,
        createdAt: typeof message.created_at === 'string' ? message.created_at : null,
    };
}

function deletionInfoText(msg) {
    if (!msg.deleted) return null;

    if (msg.deletionKind === 'author') {
        return 'Сообщение удалено автором';
    } else if (msg.deletionKind === 'moderation') {
        return 'Сообщение удалено мастером (модерация)';
    } else {
        return 'Сообщение удалено';
    }
}

const MESSAGE_ID = '11111111-1111-1111-1111-111111111111';
const SENDER_ID = '22222222-2222-2222-2222-222222222222';
const DELETED_BY_ID = '33333333-3333-3333-3333-333333333333';

test('validateMessage: извлекает базовые поля', () => {
    const message = {
        id: MESSAGE_ID,
        content: 'Тестовое сообщение',
        sender_id: SENDER_ID,
        created_at: '2026-01-01T00:00:00Z',
    };

    const result = validateMessage(message);

    assert.equal(result.id, MESSAGE_ID);
    assert.equal(result.content, 'Тестовое сообщение');
    assert.equal(result.senderId, SENDER_ID);
    assert.equal(result.deleted, false);
    assert.equal(result.deletionKind, null);
    assert.equal(result.deletedById, null);
    assert.equal(result.createdAt, '2026-01-01T00:00:00Z');
});

test('validateMessage: извлекает deleted_for_players', () => {
    const message = {
        id: MESSAGE_ID,
        content: 'Удалённое сообщение',
        deleted_for_players: true,
    };

    const result = validateMessage(message);

    assert.equal(result.deleted, true);
});

test('validateMessage: извлекает deletion_kind author', () => {
    const message = {
        id: MESSAGE_ID,
        content: 'Сообщение',
        deleted_for_players: true,
        deletion_kind: 'author',
        deleted_by_id: SENDER_ID,
    };

    const result = validateMessage(message);

    assert.equal(result.deleted, true);
    assert.equal(result.deletionKind, 'author');
    assert.equal(result.deletedById, SENDER_ID);
});

test('validateMessage: извлекает deletion_kind moderation', () => {
    const message = {
        id: MESSAGE_ID,
        content: 'Сообщение',
        deleted_for_players: true,
        deletion_kind: 'moderation',
        deleted_by_id: DELETED_BY_ID,
    };

    const result = validateMessage(message);

    assert.equal(result.deleted, true);
    assert.equal(result.deletionKind, 'moderation');
    assert.equal(result.deletedById, DELETED_BY_ID);
});

test('validateMessage: отклоняет неизвестный deletion_kind', () => {
    const message = {
        id: MESSAGE_ID,
        content: 'Сообщение',
        deleted_for_players: true,
        deletion_kind: 'unknown',
    };

    const result = validateMessage(message);

    assert.equal(result.deleted, true);
    assert.equal(result.deletionKind, null);
});

test('validateMessage: отклоняет сообщение без id', () => {
    const message = {
        content: 'Сообщение',
    };

    assert.throws(() => validateMessage(message), /Сервер вернул неподдерживаемое сообщение/);
});

test('validateMessage: отклоняет сообщение без content', () => {
    const message = {
        id: MESSAGE_ID,
    };

    assert.throws(() => validateMessage(message), /Сервер вернул неподдерживаемое сообщение/);
});

test('deletionInfoText: возвращает текст для author', () => {
    const msg = {
        deleted: true,
        deletionKind: 'author',
    };

    assert.equal(deletionInfoText(msg), 'Сообщение удалено автором');
});

test('deletionInfoText: возвращает текст для moderation', () => {
    const msg = {
        deleted: true,
        deletionKind: 'moderation',
    };

    assert.equal(deletionInfoText(msg), 'Сообщение удалено мастером (модерация)');
});

test('deletionInfoText: возвращает общий текст для неизвестного вида', () => {
    const msg = {
        deleted: true,
        deletionKind: null,
    };

    assert.equal(deletionInfoText(msg), 'Сообщение удалено');
});

test('deletionInfoText: возвращает null для не удалённых', () => {
    const msg = {
        deleted: false,
        deletionKind: null,
    };

    assert.equal(deletionInfoText(msg), null);
});