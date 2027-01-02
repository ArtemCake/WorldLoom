// tests/js/characters/sheet-values.test.mjs

// Чистая логика редактора игрового листа: разбор состояний, проверка
// числовых полей и сборка тел запросов к legacy-полям, ячейкам заклинаний
// и инвентарю.

import test from 'node:test';
import assert from 'node:assert/strict';

import {
    buildInventoryAddPayload,
    buildInventoryUpdatePayload,
    buildLegacyUpdate,
    buildSpellSlotsPayload,
    formatConditions,
    parseConditionList,
    parseDeathSave,
    parseNonNegativeInt,
    parseOptionalInt
} from '../../../frontend/src/js/features/characters/sheet-values.js';

test('parseOptionalInt: пустая строка даёт null, число разбирается', () => {
    assert.equal(parseOptionalInt('', 'Поле'), null);
    assert.equal(parseOptionalInt('  ', 'Поле'), null);
    assert.equal(parseOptionalInt('42', 'Поле'), 42);
    assert.equal(parseOptionalInt('-5', 'Поле'), -5);
    assert.equal(parseOptionalInt(7, 'Поле'), 7);
});

test('parseOptionalInt: нецелое и вне диапазона вызывают ошибку', () => {
    assert.throws(() => parseOptionalInt('1.5', 'Поле'), /целое число/);
    assert.throws(() => parseOptionalInt('abc', 'Поле'), /целое число/);
    assert.throws(() => parseOptionalInt('99999999999999', 'Поле'), /диапазона/);
});

test('parseNonNegativeInt: требует значение и отрицательные запрещены', () => {
    assert.equal(parseNonNegativeInt('10', 'Хиты'), 10);
    assert.throws(() => parseNonNegativeInt('', 'Хиты'), /укажите значение/);
    assert.throws(() => parseNonNegativeInt('-1', 'Хиты'), /отрицательным/);
});

test('parseDeathSave: диапазон от 0 до 3', () => {
    assert.equal(parseDeathSave('0', 'Успех'), 0);
    assert.equal(parseDeathSave('3', 'Провал'), 3);
    assert.equal(parseDeathSave('', 'Успех'), null);
    assert.throws(() => parseDeathSave('4', 'Успех'), /от 0 до 3/);
    assert.throws(() => parseDeathSave('-1', 'Успех'), /от 0 до 3/);
});

test('parseConditionList: строка и список очищаются от пустых', () => {
    assert.deepEqual(parseConditionList('отравлен, без сознания'), ['отравлен', 'без сознания']);
    assert.deepEqual(parseConditionList(''), []);
    assert.deepEqual(parseConditionList([' парализован ', '', 'окаменел']), ['парализован', 'окаменел']);
    assert.deepEqual(parseConditionList(null), []);
});

test('formatConditions: список в строку, не-список в пустую строку', () => {
    assert.equal(formatConditions(['отравлен', 'без сознания']), 'отравлен, без сознания');
    assert.equal(formatConditions(null), '');
    assert.equal(formatConditions({ foo: 1 }), '');
});

test('buildLegacyUpdate: включает только заполненные поля и состояния', () => {
    const body = buildLegacyUpdate(4, {
        hpCurrent: '12',
        hpTemp: '',
        deathSuccess: '1',
        deathFailure: '',
        conditionsText: 'отравлен'
    });

    assert.deepEqual(body, {
        expected_revision: 4,
        hp_current: 12,
        death_save_successes: 1,
        conditions: ['отравлен']
    });
});

test('buildLegacyUpdate: пустая строка состояний очищает список', () => {
    const body = buildLegacyUpdate(1, { conditionsText: '' });

    assert.deepEqual(body, { expected_revision: 1, conditions: [] });
});

test('buildLegacyUpdate: отрицательные хиты вызывают ошибку', () => {
    assert.throws(() => buildLegacyUpdate(1, { hpCurrent: '-3' }), /отрицательным/);
});

test('buildSpellSlotsPayload: нормализует уровни и отбрасывает пустые', () => {
    const body = buildSpellSlotsPayload(2, {
        1: { 1: 2, 2: 0 },
        2: {},
        3: { 1: 1 }
    });

    assert.deepEqual(body, {
        expected_revision: 2,
        slots: {
            1: { 1: 2, 2: 0 },
            3: { 1: 1 }
        }
    });
});

test('buildSpellSlotsPayload: пустой ввод даёт пустые ячейки', () => {
    assert.deepEqual(buildSpellSlotsPayload(1, {}), { expected_revision: 1, slots: {} });
});

test('buildInventoryAddPayload: предмет и количество', () => {
    assert.deepEqual(buildInventoryAddPayload('item-1', '3', ''), {
        item_id: 'item-1',
        quantity: 3
    });
    assert.deepEqual(buildInventoryAddPayload('item-1', '', 'Меч'), {
        item_id: 'item-1',
        quantity: 1,
        custom_name: 'Меч'
    });
});

test('buildInventoryAddPayload: без предмета и с нулевым количеством ошибка', () => {
    assert.throws(() => buildInventoryAddPayload('', '1', ''), /Выберите предмет/);
    assert.throws(() => buildInventoryAddPayload('item-1', '0', ''), /не менее одного/);
});

test('buildInventoryUpdatePayload: только определённые поля', () => {
    const body = buildInventoryUpdatePayload({
        quantity: '5',
        isAttuned: true,
        isEquipped: false,
        equippedSlot: '  оружие  ',
        ammoCount: '10',
        chargesCurrent: '',
        customName: ''
    });

    assert.deepEqual(body, {
        quantity: 5,
        is_attuned: true,
        is_equipped: false,
        equipped_slot: 'оружие',
        ammo_count: 10
    });
});

test('buildInventoryUpdatePayload: пустой объект даёт пустое тело', () => {
    assert.deepEqual(buildInventoryUpdatePayload({}), {});
});

test('buildInventoryUpdatePayload: количество меньше одного вызывает ошибку', () => {
    assert.throws(() => buildInventoryUpdatePayload({ quantity: '0' }), /не менее одного/);
});