// tests/js/games/combat-outcomes-values.test.mjs

// Исходы стороны, завершающие бой по правилам: разбор выдачи и подготовка
// запросов (ТЗ §6.4, ПР-17).

import test from 'node:test';
import assert from 'node:assert/strict';

import {
    MAX_OUTCOME_NOTE_LENGTH,
    MAX_OUTCOME_SIDE_LENGTH,
    buildCombatOutcomeDecision,
    buildCombatOutcomePayload,
    describeCombatOutcome,
    parseCombatOutcomeCode,
    parseCombatOutcomeSideKey,
    validateCombatOutcome,
    validateCombatOutcomeList
} from '../../../frontend/src/js/features/games/combat-outcomes-values.js';

const SESSION_ID = '11111111-1111-1111-1111-111111111111';

function outcomeData(overrides = {}) {
    return {
        id: '22222222-2222-2222-2222-222222222222',
        session_id: SESSION_ID,
        side_key: 'Орк',
        outcome_code: 'surrender',
        note: 'Орк бросает оружие',
        status: 'pending',
        created_by: '33333333-3333-3333-3333-333333333333',
        decided_at: null,
        ...overrides
    };
}

test('parseCombatOutcomeCode: принимает нейтрализацию, сдачу и побег', () => {
    assert.equal(parseCombatOutcomeCode('neutralized'), 'neutralized');
    assert.equal(parseCombatOutcomeCode(' surrender '), 'surrender');
    assert.equal(parseCombatOutcomeCode('fled'), 'fled');
});

test('parseCombatOutcomeCode: отклоняет неизвестный исход', () => {
    assert.throws(() => parseCombatOutcomeCode('draw'), /Исход стороны/);
    assert.throws(() => parseCombatOutcomeCode(''), /Исход стороны/);
});

test('parseCombatOutcomeSideKey: обрезает пробелы и требует сторону', () => {
    assert.equal(parseCombatOutcomeSideKey('  враги  '), 'враги');
    assert.throws(() => parseCombatOutcomeSideKey('   '), /Сторона исхода/);
    assert.throws(() => parseCombatOutcomeSideKey('а'.repeat(MAX_OUTCOME_SIDE_LENGTH + 1)), /Сторона исхода/);
});

test('validateCombatOutcome: разбирает исход и отбрасывает служебные поля', () => {
    const parsed = validateCombatOutcome(outcomeData(), SESSION_ID);

    assert.equal(parsed.id, '22222222-2222-2222-2222-222222222222');
    assert.equal(parsed.sideKey, 'Орк');
    assert.equal(parsed.outcomeCode, 'surrender');
    assert.equal(parsed.note, 'Орк бросает оружие');
    assert.equal(parsed.status, 'pending');
    assert.equal(parsed.createdBy, '33333333-3333-3333-3333-333333333333');
    assert.equal(parsed.decidedAt, null);
});

test('validateCombatOutcome: отклоняет исход другой сессии', () => {
    assert.throws(
        () => validateCombatOutcome(outcomeData({ session_id: '44444444-4444-4444-4444-444444444444' }), SESSION_ID),
        /другой сессии/
    );
});

test('validateCombatOutcome: отклоняет неизвестный код и состояние', () => {
    assert.throws(() => validateCombatOutcome(outcomeData({ outcome_code: 'draw' }), SESSION_ID), /неизвестный исход/);
    assert.throws(() => validateCombatOutcome(outcomeData({ status: 'draft' }), SESSION_ID), /неизвестное состояние/);
});

test('validateCombatOutcome: отклоняет пустую сторону', () => {
    assert.throws(() => validateCombatOutcome(outcomeData({ side_key: '   ' }), SESSION_ID), /сторону исхода/);
});

test('validateCombatOutcomeList: отклоняет не список', () => {
    assert.throws(() => validateCombatOutcomeList({}, SESSION_ID), /список исходов/);
    assert.equal(validateCombatOutcomeList([outcomeData()], SESSION_ID).length, 1);
});

test('buildCombatOutcomePayload: без пояснения передаёт сторону и код', () => {
    assert.deepEqual(
        buildCombatOutcomePayload({ sideKey: ' Орк ', outcomeCode: 'fled', note: '   ' }),
        { side_key: 'Орк', outcome_code: 'fled' }
    );
});

test('buildCombatOutcomePayload: передаёт пояснение', () => {
    assert.deepEqual(
        buildCombatOutcomePayload({ sideKey: 'враги', outcomeCode: 'surrender', note: ' Сдаются ' }),
        { side_key: 'враги', outcome_code: 'surrender', note: 'Сдаются' }
    );
});

test('buildCombatOutcomePayload: отклоняет слишком длинное пояснение', () => {
    assert.throws(
        () => buildCombatOutcomePayload({
            sideKey: 'Орк',
            outcomeCode: 'surrender',
            note: 'а'.repeat(MAX_OUTCOME_NOTE_LENGTH + 1)
        }),
        /Пояснение исхода/
    );
});

test('buildCombatOutcomeDecision: подтверждение и отклонение', () => {
    assert.deepEqual(buildCombatOutcomeDecision({ accepted: true }), { accepted: true });
    assert.deepEqual(buildCombatOutcomeDecision({ accepted: false }), { accepted: false });
    assert.throws(() => buildCombatOutcomeDecision({ accepted: 'yes' }), /принято или отклонено/);
});

test('describeCombatOutcome: складывает сторону, исход, пояснение и состояние', () => {
    const parsed = validateCombatOutcome(outcomeData(), SESSION_ID);

    assert.equal(
        describeCombatOutcome(parsed),
        'Орк: сдача стороны — Орк бросает оружие. ждёт подтверждения мастера.'
    );
    assert.equal(
        describeCombatOutcome(validateCombatOutcome(outcomeData({ note: null, status: 'applied' }), SESSION_ID)),
        'Орк: сдача стороны. бой завершён по правилам.'
    );
});
