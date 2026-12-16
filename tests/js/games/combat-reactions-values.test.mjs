// tests/js/games/combat-reactions-values.test.mjs

// Окна реакций боя: разбор выдачи и подготовка запросов (ТЗ §6.4, ПР-17).

import test from 'node:test';
import assert from 'node:assert/strict';

import {
    MAX_DECISION_LENGTH,
    MAX_TRIGGER_LENGTH,
    buildDecisionPayload,
    buildReactionPayload,
    describeReaction,
    validateReactionList,
    validateReactionWindow
} from '../../../frontend/src/js/features/games/combat-reactions-values.js';

const SESSION_ID = '11111111-1111-1111-1111-111111111111';

function windowData(overrides = {}) {
    return {
        id: '22222222-2222-2222-2222-222222222222',
        session_id: SESSION_ID,
        reactor: 'Герой',
        trigger: 'Атака гоблина',
        mode: 'manual',
        status: 'pending',
        decision: null,
        created_at: '2026-12-13T10:00:00',
        decided_at: null,
        created_by: '33333333-3333-3333-3333-333333333333',
        ...overrides
    };
}

test('validateReactionWindow: разбирает окно и отбрасывает служебные поля', () => {
    const parsed = validateReactionWindow(windowData(), SESSION_ID);

    assert.equal(parsed.id, '22222222-2222-2222-2222-222222222222');
    assert.equal(parsed.reactor, 'Герой');
    assert.equal(parsed.trigger, 'Атака гоблина');
    assert.equal(parsed.mode, 'manual');
    assert.equal(parsed.status, 'pending');
    assert.equal(parsed.decision, null);
    assert.equal(parsed.decidedAt, null);
    assert.equal('created_by' in parsed, false);
});

test('validateReactionWindow: отклоняет окно другой сессии', () => {
    assert.throws(
        () => validateReactionWindow(windowData({ session_id: '44444444-4444-4444-4444-444444444444' }), SESSION_ID),
        /другой сессии/
    );
});

test('validateReactionWindow: отклоняет неизвестные режим и состояние', () => {
    assert.throws(() => validateReactionWindow(windowData({ mode: 'telepathy' }), SESSION_ID), /режим/);
    assert.throws(() => validateReactionWindow(windowData({ status: 'unknown' }), SESSION_ID), /состояние/);
});

test('validateReactionWindow: отклоняет окно без участника и повода', () => {
    assert.throws(() => validateReactionWindow(windowData({ reactor: '  ' }), SESSION_ID), /участника/);
    assert.throws(() => validateReactionWindow(windowData({ trigger: null }), SESSION_ID), /повода/);
});

test('validateReactionList: разбирает список окон', () => {
    const list = validateReactionList([windowData(), windowData({ id: '55555555-5555-5555-5555-555555555555' })], SESSION_ID);

    assert.equal(list.length, 2);
    assert.throws(() => validateReactionList({}, SESSION_ID), /список окон/);
});

test('buildReactionPayload: ручная подача не несёт решения', () => {
    assert.deepEqual(buildReactionPayload({
        reactor: '  Герой ',
        trigger: ' Атака гоблина ',
        mode: 'manual',
        decision: ''
    }), { reactor: 'Герой', trigger: 'Атака гоблина', mode: 'manual' });
});

test('buildReactionPayload: автоматическая подача требует решение', () => {
    assert.deepEqual(buildReactionPayload({
        reactor: 'Герой',
        trigger: 'Провал скрытности',
        mode: 'automatic',
        decision: 'Заметил засаду'
    }), {
        reactor: 'Герой',
        trigger: 'Провал скрытности',
        mode: 'automatic',
        decision: 'Заметил засаду'
    });

    assert.throws(
        () => buildReactionPayload({ reactor: 'Герой', trigger: 'Повод', mode: 'automatic', decision: ' ' }),
        /готовое решение/
    );
});

test('buildReactionPayload: отклоняет решение при ручной подаче', () => {
    assert.throws(
        () => buildReactionPayload({ reactor: 'Герой', trigger: 'Повод', mode: 'manual', decision: 'Принято' }),
        /до ответа мастера/
    );
});

test('buildReactionPayload: отклоняет пустого участника и длинный повод', () => {
    assert.throws(() => buildReactionPayload({ reactor: '', trigger: 'Повод' }), /участника/);
    assert.throws(
        () => buildReactionPayload({ reactor: 'Герой', trigger: 'а'.repeat(MAX_TRIGGER_LENGTH + 1) }),
        /Повод реакции/
    );
});

test('buildDecisionPayload: решение мастера', () => {
    assert.deepEqual(buildDecisionPayload({ accepted: true }), { accepted: true, decision: null });
    assert.deepEqual(buildDecisionPayload({ accepted: false, decision: ' Позже ' }), {
        accepted: false,
        decision: 'Позже'
    });

    assert.throws(() => buildDecisionPayload({ accepted: 'да' }), /принято или отклонено/);
    assert.throws(
        () => buildDecisionPayload({ accepted: true, decision: 'я'.repeat(MAX_DECISION_LENGTH + 1) }),
        /Решение реакции/
    );
});

test('describeReaction: перечисляет режим и состояние', () => {
    assert.equal(
        describeReaction(validateReactionWindow(windowData(), SESSION_ID)),
        'Герой — Атака гоблина (ручная подача): ожидает решения.'
    );

    assert.equal(
        describeReaction(validateReactionWindow(windowData({ status: 'resolved', decision: 'Принято' }), SESSION_ID)),
        'Герой — Атака гоблина (ручная подача): принято. Решение: Принято.'
    );
});
