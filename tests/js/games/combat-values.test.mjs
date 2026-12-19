// tests/js/games/combat-values.test.mjs

// Длительность раунда и проверка состояния очереди боя (ТЗ §6.4, ПР-17).

import test from 'node:test';
import assert from 'node:assert/strict';

import { MAX_ROUND_SECONDS, parseInitiativeModifier, parseOrderSort, parseRoundDuration, readInitiativeRoll, readOrderSort, validateCombatState } from '../../../frontend/src/js/features/games/combat-values.js';

const SESSION_ID = '11111111-1111-1111-1111-111111111111';

function combatState(overrides = {}) {
    return {
        session_id: SESSION_ID,
        session_active: true,
        combat_active: true,
        order_mode: 'sequential',
        turn_order: [{ name: 'Герой', initiative: 15 }],
        current_index: 0,
        round_number: 1,
        round_duration_seconds: null,
        pending_reaction: null,
        ...overrides,
    };
}

test('parseRoundDuration: пустое значение означает отсутствие срока', () => {
    assert.equal(parseRoundDuration(''), null);
    assert.equal(parseRoundDuration('   '), null);
    assert.equal(parseRoundDuration(null), null);
    assert.equal(parseRoundDuration(undefined), null);
});

test('parseRoundDuration: принимает целые секунды', () => {
    assert.equal(parseRoundDuration('6'), 6);
    assert.equal(parseRoundDuration(' 12 '), 12);
    assert.equal(parseRoundDuration(String(MAX_ROUND_SECONDS)), MAX_ROUND_SECONDS);
});

test('parseRoundDuration: отклоняет нецелое и выход за предел', () => {
    assert.throws(() => parseRoundDuration('0'), /Длительность раунда/);
    assert.throws(() => parseRoundDuration('-6'), /Длительность раунда/);
    assert.throws(() => parseRoundDuration('6.5'), /Длительность раунда/);
    assert.throws(() => parseRoundDuration(String(MAX_ROUND_SECONDS + 1)), /Длительность раунда/);
    assert.throws(() => parseRoundDuration('abc'), /Длительность раунда/);
});

test('parseOrderSort: принимает ручной и расчётный порядок', () => {
    assert.equal(parseOrderSort('manual'), 'manual');
    assert.equal(parseOrderSort(' initiative '), 'initiative');
});

test('parseOrderSort: отклоняет неизвестный способ', () => {
    assert.throws(() => parseOrderSort('dice'), /Порядок ходов/);
    assert.throws(() => parseOrderSort(''), /Порядок ходов/);
    assert.throws(() => parseOrderSort(null), /Порядок ходов/);
});

test('readOrderSort: без поля форма остаётся в ручном режиме', () => {
    const form = { elements: { namedItem: () => null } };

    assert.equal(readOrderSort(form), 'manual');
});

test('readOrderSort: читает выбранный способ и проверяет значение', () => {
    const form = (value) => ({ elements: { namedItem: () => ({ value }) } });

    assert.equal(readOrderSort(form('initiative')), 'initiative');
    assert.throws(() => readOrderSort(form('dice')), /Порядок ходов/);
});

test('validateCombatState: сохраняет срок раунда', () => {
    const state = validateCombatState(combatState({ round_duration_seconds: 6 }), SESSION_ID);
    assert.equal(state.round_duration_seconds, 6);
    assert.equal(state.hasTracker, true);
});

test('validateCombatState: отсутствие срока допустимо', () => {
    const state = validateCombatState(combatState(), SESSION_ID);
    assert.equal(state.round_duration_seconds, null);
});

test('validateCombatState: отклоняет некорректный срок', () => {
    assert.throws(() => validateCombatState(combatState({ round_duration_seconds: 0 }), SESSION_ID), /длительность раунда/);
    assert.throws(() => validateCombatState(combatState({ round_duration_seconds: 1.5 }), SESSION_ID), /длительность раунда/);
    assert.throws(() => validateCombatState(combatState({ round_duration_seconds: MAX_ROUND_SECONDS + 1 }), SESSION_ID), /длительность раунда/);
});

test('validateCombatState: без трекера срок не задан', () => {
    const state = validateCombatState(combatState({
        combat_active: false,
        turn_order: [],
        current_index: null,
        round_number: null,
        round_duration_seconds: null,
    }), SESSION_ID);

    assert.equal(state.hasTracker, false);
    assert.equal(state.round_duration_seconds, null);
});

test('parseInitiativeModifier: пустое значение означает бросок без модификатора', () => {
    assert.equal(parseInitiativeModifier(''), null);
    assert.equal(parseInitiativeModifier('   '), null);
    assert.equal(parseInitiativeModifier(null), null);
    assert.equal(parseInitiativeModifier(undefined), null);
});

test('parseInitiativeModifier: принимает ссылки показателей профиля', () => {
    assert.equal(parseInitiativeModifier('attribute.wisdom'), 'attribute.wisdom');
    assert.equal(parseInitiativeModifier(' stat.perception '), 'stat.perception');
    assert.equal(parseInitiativeModifier('attribute.dex_2'), 'attribute.dex_2');
});

test('parseInitiativeModifier: отклоняет числа и чужой синтаксис', () => {
    assert.throws(() => parseInitiativeModifier('7'), /Модификатор инициативы/);
    assert.throws(() => parseInitiativeModifier('1d20'), /Модификатор инициативы/);
    assert.throws(() => parseInitiativeModifier('attribute.'), /Модификатор инициативы/);
    assert.throws(() => parseInitiativeModifier('skill.wisdom'), /Модификатор инициативы/);
    assert.throws(() => parseInitiativeModifier('attribute.Мудрость'), /Модификатор инициативы/);
});

test('readInitiativeRoll: без флажка модификатор не читается', () => {
    const form = {
        elements: {
            namedItem: (name) => (name === 'roll_initiative'
                ? { checked: false }
                : { value: 'attribute.wisdom' }),
        },
    };

    assert.deepEqual(readInitiativeRoll(form), { roll: false, modifier: null });
});

test('readInitiativeRoll: читает флажок и модификатор', () => {
    const form = (modifier) => ({
        elements: {
            namedItem: (name) => (name === 'roll_initiative'
                ? { checked: true }
                : { value: modifier }),
        },
    });

    assert.deepEqual(readInitiativeRoll(form('attribute.wisdom')), { roll: true, modifier: 'attribute.wisdom' });
    assert.deepEqual(readInitiativeRoll(form('')), { roll: true, modifier: null });
    assert.throws(() => readInitiativeRoll(form('7')), /Модификатор инициативы/);
});

test('readInitiativeRoll: без полей формы бросок выключен', () => {
    const form = { elements: { namedItem: () => null } };

    assert.deepEqual(readInitiativeRoll(form), { roll: false, modifier: null });
});