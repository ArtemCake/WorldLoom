// tests/js/games/scene-clock-values.test.mjs

// Шкала игрового времени сцены: формат и подготовка запросов (ТЗ §6.4, ПР-17).

import test from 'node:test';
import assert from 'node:assert/strict';

import {
    MAX_SCENE_CLOCK_ADVANCE_SECONDS,
    MAX_SCENE_CLOCK_SECONDS,
    buildAdvancePayload,
    buildSetPayload,
    formatClock,
    validateClock
} from '../../../frontend/src/js/features/games/scene-clock-values.js';

const SCENE_ID = '66666666-6666-6666-6666-666666666666';

function clockData(overrides = {}) {
    return {
        scene_id: SCENE_ID,
        elapsed_seconds: 3_690,
        last_reason: 'Долгий отдых',
        updated_by: '77777777-7777-7777-7777-777777777777',
        updated_at: '2026-12-13T10:00:00',
        ...overrides
    };
}

test('formatClock: разлагает время на сутки, часы, минуты и секунды', () => {
    assert.equal(formatClock(0), '0 с');
    assert.equal(formatClock(45), '45 с');
    assert.equal(formatClock(300), '5 мин');
    assert.equal(formatClock(3_690), '1 ч 1 мин 30 с');
    assert.equal(formatClock(90_061), '1 сут 1 ч 1 мин 1 с');
});

test('formatClock: отклоняет нецелое и отрицательное значение', () => {
    assert.throws(() => formatClock(-1), /неотрицательным целым/);
    assert.throws(() => formatClock(1.5), /неотрицательным целым/);
    assert.throws(() => formatClock('90'), /неотрицательным целым/);
});

test('buildAdvancePayload: продвижение вне боя', () => {
    assert.deepEqual(buildAdvancePayload({ seconds: ' 90 ', reason: ' Скрытное движение ' }), {
        seconds: 90,
        reason: 'Скрытное движение'
    });

    assert.deepEqual(buildAdvancePayload({ seconds: '10' }), { seconds: 10, reason: null });

    assert.throws(() => buildAdvancePayload({ seconds: '' }), /длительность/);
    assert.throws(() => buildAdvancePayload({ seconds: '0' }), /от 1 до/);
    assert.throws(() => buildAdvancePayload({ seconds: String(MAX_SCENE_CLOCK_ADVANCE_SECONDS + 1) }), /от 1 до/);
    assert.throws(() => buildAdvancePayload({ seconds: '1.5' }), /целым числом/);
});

test('buildAdvancePayload: отклоняет длинную причину', () => {
    assert.throws(
        () => buildAdvancePayload({ seconds: '10', reason: 'я'.repeat(201) }),
        /Причина не длиннее/
    );
});

test('buildSetPayload: ручная корректировка хранит поле сервера', () => {
    assert.deepEqual(buildSetPayload({ elapsedSeconds: '0', reason: 'Новая сцена' }), {
        elapsed_seconds: 0,
        reason: 'Новая сцена'
    });

    assert.deepEqual(buildSetPayload({ elapsedSeconds: String(MAX_SCENE_CLOCK_SECONDS) }), {
        elapsed_seconds: MAX_SCENE_CLOCK_SECONDS,
        reason: null
    });

    assert.throws(() => buildSetPayload({ elapsedSeconds: '-1' }), /от 0 до/);
    assert.throws(() => buildSetPayload({ elapsedSeconds: String(MAX_SCENE_CLOCK_SECONDS + 1) }), /от 0 до/);
    assert.throws(() => buildSetPayload({ elapsedSeconds: '90.5' }), /целым числом/);
});

test('validateClock: разбирает шкалу и отбрасывает служебные поля', () => {
    const parsed = validateClock(clockData(), SCENE_ID);

    assert.equal(parsed.sceneId, SCENE_ID);
    assert.equal(parsed.elapsedSeconds, 3_690);
    assert.equal(parsed.lastReason, 'Долгий отдых');
    assert.equal('updated_by' in parsed, false);
});

test('validateClock: отклоняет шкалу другой сцены и некорректное значение', () => {
    assert.throws(
        () => validateClock(clockData({ scene_id: '88888888-8888-8888-8888-888888888888' }), SCENE_ID),
        /другой сцены/
    );

    assert.throws(() => validateClock(clockData({ elapsed_seconds: -1 }), SCENE_ID), /шкалы сцены/);
    assert.throws(() => validateClock(clockData({ elapsed_seconds: 1.5 }), SCENE_ID), /шкалы сцены/);
    assert.throws(
        () => validateClock(clockData({ elapsed_seconds: MAX_SCENE_CLOCK_SECONDS + 1 }), SCENE_ID),
        /шкалы сцены/
    );
});
