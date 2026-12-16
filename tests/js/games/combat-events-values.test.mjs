// tests/js/games/combat-events-values.test.mjs

// События правил, запускающие бой: разбор выдачи и подготовка запросов (ТЗ §6.4, ПР-17).

import test from 'node:test';
import assert from 'node:assert/strict';

import {
    MAX_EVENT_NOTE_LENGTH,
    buildCombatEventDecision,
    buildCombatEventPayload,
    describeCombatEvent,
    parseCombatEventCode,
    validateCombatEvent,
    validateCombatEventList
} from '../../../frontend/src/js/features/games/combat-events-values.js';

const SESSION_ID = '11111111-1111-1111-1111-111111111111';

function eventData(overrides = {}) {
    return {
        id: '22222222-2222-2222-2222-222222222222',
        session_id: SESSION_ID,
        event_code: 'attack',
        note: 'Засада у брода',
        proposed_order: [{ name: 'Герой', initiative: 15 }],
        status: 'pending',
        created_by: '33333333-3333-3333-3333-333333333333',
        decided_at: null,
        ...overrides
    };
}

test('parseCombatEventCode: принимает нападение и провал скрытности', () => {
    assert.equal(parseCombatEventCode('attack'), 'attack');
    assert.equal(parseCombatEventCode(' stealth_failed '), 'stealth_failed');
});

test('parseCombatEventCode: отклоняет неизвестное событие', () => {
    assert.throws(() => parseCombatEventCode('parley'), /Событие правил/);
    assert.throws(() => parseCombatEventCode(''), /Событие правил/);
});

test('validateCombatEvent: разбирает событие и отбрасывает служебные поля', () => {
    const parsed = validateCombatEvent(eventData(), SESSION_ID);

    assert.equal(parsed.id, '22222222-2222-2222-2222-222222222222');
    assert.equal(parsed.eventCode, 'attack');
    assert.equal(parsed.note, 'Засада у брода');
    assert.equal(parsed.status, 'pending');
    assert.equal(parsed.createdBy, '33333333-3333-3333-3333-333333333333');
    assert.equal(parsed.proposedOrder.length, 1);
    assert.equal(parsed.decidedAt, null);
});

test('validateCombatEvent: отклоняет событие другой сессии', () => {
    assert.throws(
        () => validateCombatEvent(eventData({ session_id: '44444444-4444-4444-4444-444444444444' }), SESSION_ID),
        /другой сессии/
    );
});

test('validateCombatEvent: отклоняет неизвестный код и состояние', () => {
    assert.throws(() => validateCombatEvent(eventData({ event_code: 'parley' }), SESSION_ID), /неизвестное событие/);
    assert.throws(() => validateCombatEvent(eventData({ status: 'draft' }), SESSION_ID), /неизвестное состояние/);
});

test('validateCombatEventList: отклоняет не список', () => {
    assert.throws(() => validateCombatEventList({}, SESSION_ID), /список событий/);
    assert.equal(validateCombatEventList([eventData()], SESSION_ID).length, 1);
});

test('buildCombatEventPayload: без состава и пояснения передаёт только код', () => {
    assert.deepEqual(
        buildCombatEventPayload({ eventCode: 'stealth_failed', note: '   ' }),
        { event_code: 'stealth_failed' }
    );
});

test('buildCombatEventPayload: передаёт пояснение и предложенный состав', () => {
    assert.deepEqual(
        buildCombatEventPayload({
            eventCode: 'attack',
            note: ' Засада ',
            combatants: [{ name: 'Герой', initiative: 15 }]
        }),
        {
            event_code: 'attack',
            note: 'Засада',
            proposed_order: [{ name: 'Герой', initiative: 15 }]
        }
    );
});

test('buildCombatEventPayload: отклоняет слишком длинное пояснение', () => {
    assert.throws(
        () => buildCombatEventPayload({ eventCode: 'attack', note: 'а'.repeat(MAX_EVENT_NOTE_LENGTH + 1) }),
        /Пояснение события/
    );
});

test('buildCombatEventDecision: подтверждение без состава не шлёт лишних полей', () => {
    assert.deepEqual(buildCombatEventDecision({ accepted: true }), { accepted: true });
});

test('buildCombatEventDecision: подтверждение с составом передаёт его мастеру', () => {
    assert.deepEqual(
        buildCombatEventDecision({ accepted: true, combatants: [{ name: 'Орк', initiative: 12 }] }),
        { accepted: true, combatants: [{ name: 'Орк', initiative: 12 }] }
    );
});

test('buildCombatEventDecision: отклонение не передаёт состав', () => {
    assert.deepEqual(
        buildCombatEventDecision({ accepted: false, combatants: [{ name: 'Орк', initiative: 12 }] }),
        { accepted: false }
    );
    assert.throws(() => buildCombatEventDecision({ accepted: 'yes' }), /принято или отклонено/);
});

test('describeCombatEvent: складывает причину, пояснение и состояние', () => {
    const parsed = validateCombatEvent(eventData(), SESSION_ID);

    assert.equal(describeCombatEvent(parsed), 'нападение — Засада у брода: ждёт подтверждения мастера.');
});
