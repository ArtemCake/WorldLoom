// tests/js/games/npc-behaviour-values.test.mjs

import assert from 'node:assert/strict';
import test from 'node:test';

import {
    buildKnowledgePayload,
    buildPayload,
    describeDecision,
    describeMessages,
    describePerception,
    describeStatus,
    formatRoute,
    MAX_HEARING_RADIUS,
    MAX_KNOWLEDGE_TEXT,
    MAX_PERCEPTION_RADIUS,
    parseRoute,
    validateBehaviour,
    validatePerception,
    validateStep
} from '../../../frontend/src/js/features/games/npc-behaviour-values.js';

const GAME_ID = '11111111-1111-4111-8111-111111111111';
const NPC_ID = '22222222-2222-4222-8222-222222222222';
const SCENE_ID = '33333333-3333-4333-8333-333333333333';
const TOKEN_ID = '44444444-4444-4444-8444-444444444444';

function behaviour(overrides = {}) {
    return {
        id: '55555555-5555-4555-8555-555555555555',
        game_id: GAME_ID,
        npc_id: NPC_ID,
        scene_id: SCENE_ID,
        mode: 'automatic',
        profile: 'patrol',
        status: 'active',
        perception_radius: 6,
        hearing_radius: 0,
        route_json: [],
        target_token_id: null,
        last_known_json: null,
        last_decision_json: null,
        ...overrides
    };
}

function perception(overrides = {}) {
    return {
        available: true,
        reason: null,
        scene_id: SCENE_ID,
        npc_token_id: TOKEN_ID,
        radius: 6,
        tokens: [],
        ...overrides
    };
}

function formValues(entries = {}) {
    const values = new FormData();

    values.set('mode', 'automatic');
    values.set('profile', 'patrol');
    values.set('perception_radius', '8');
    values.set('hearing_radius', '0');
    values.set('route', '');
    values.set('target_token_id', '');

    for (const [name, value] of Object.entries(entries)) {
        values.set(name, value);
    }

    return values;
}

// --- Маршрут -------------------------------------------------------------- //

test('маршрут: пустая строка даёт пустой список', () => {
    assert.deepEqual(parseRoute(''), []);
    assert.deepEqual(parseRoute('   '), []);
    assert.equal(formatRoute([]), '');
});

test('маршрут: пары «x,y» разбираются в точки', () => {
    assert.deepEqual(parseRoute('1,2; 3,4'), [
        { grid_x: 1, grid_y: 2 },
        { grid_x: 3, grid_y: 4 }
    ]);
    assert.equal(formatRoute([{ grid_x: 1, grid_y: 2 }, { grid_x: -3, grid_y: 0 }]), '1,2; -3,0');
});

test('маршрут: формат точки проверяется', () => {
    assert.throws(() => parseRoute('abc'), /должна быть парой чисел/);
    assert.throws(() => parseRoute('1;2'), /должна быть парой чисел/);
    assert.throws(() => parseRoute('1.5,2'), /должна быть парой чисел/);
});

test('маршрут: повторяющиеся точки отклоняются', () => {
    assert.throws(() => parseRoute('1,2; 1,2'), /повторяются/);
});

test('маршрут: длина и координаты ограничены', () => {
    const many = Array.from({ length: 101 }, (_, index) => `${index},${index}`).join('; ');

    assert.throws(() => parseRoute(many), /не больше 100/);
    assert.throws(() => parseRoute('1000001,0'), /вне допустимого диапазона/);
});

test('маршрут: formatRoute отбрасывает битые записи', () => {
    assert.equal(formatRoute([{ grid_x: 1, grid_y: 2 }, null, { grid_x: 'x', grid_y: 1 }]), '1,2');
    assert.equal(formatRoute(null), '');
});

// --- Тело запроса --------------------------------------------------------- //

test('отправка: полный набор полей', () => {
    const payload = buildPayload(formValues({
        route: '1,2; 3,4',
        target_token_id: TOKEN_ID
    }), { sceneId: SCENE_ID });

    assert.deepEqual(payload, {
        mode: 'automatic',
        profile: 'patrol',
        perception_radius: 8,
        hearing_radius: 0,
        route: [{ grid_x: 1, grid_y: 2 }, { grid_x: 3, grid_y: 4 }],
        scene_id: SCENE_ID,
        target_token_id: TOKEN_ID
    });
});

test('отправка: снятие цели не смешивается с её установкой', () => {
    const payload = buildPayload(formValues({ clear_target: 'on' }));

    assert.equal(payload.clear_target, true);
    assert.equal('target_token_id' in payload, false);

    // Схема создания «clear_target» не принимает: при создании поле не уходит.
    assert.equal('clear_target' in buildPayload(formValues({ clear_target: 'on' }), { create: true }), false);

    assert.throws(
        () => buildPayload(formValues({ target_token_id: TOKEN_ID, clear_target: 'on' })),
        /одновременно/
    );
});

test('отправка: режим, профиль и радиус проверяются', () => {
    assert.throws(() => buildPayload(formValues({ mode: 'sleep' })), /режим/);
    assert.throws(() => buildPayload(formValues({ profile: 'run' })), /профиль/);
    assert.throws(() => buildPayload(formValues({ perception_radius: '' })), /Радиус/);
    assert.throws(
        () => buildPayload(formValues({ perception_radius: String(MAX_PERCEPTION_RADIUS + 1) })),
        /от 0 до 60/
    );
    assert.throws(
        () => buildPayload(formValues({ hearing_radius: String(MAX_HEARING_RADIUS + 1) })),
        /Радиус слуха/
    );
});

test('отправка: слух попадает в тело запроса', () => {
    const payload = buildPayload(formValues({ hearing_radius: '4' }));

    assert.equal(payload.hearing_radius, 4);
});

// --- Знания от мастера ------------------------------------------------ //

test('знание: позиция цели требует токен', () => {
    assert.deepEqual(buildKnowledgePayload({ kind: 'target_position', targetTokenId: TOKEN_ID }), {
        kind: 'target_position',
        target_token_id: TOKEN_ID
    });
    assert.throws(() => buildKnowledgePayload({ kind: 'target_position' }), /Выберите токен/);
});

test('знание: заметка требует текст и не берёт токен', () => {
    assert.deepEqual(buildKnowledgePayload({ kind: 'note', text: '  Слышал шаги  ' }), {
        kind: 'note',
        text: 'Слышал шаги'
    });
    assert.throws(() => buildKnowledgePayload({ kind: 'note', text: '   ' }), /Текст заметки/);
    assert.throws(
        () => buildKnowledgePayload({ kind: 'note', text: 'а'.repeat(MAX_KNOWLEDGE_TEXT + 1) }),
        /длиннее/
    );
});

// --- Проверка ответа сервера ---------------------------------------------- //

test('настройка: ответ сервера проверяется', () => {
    assert.equal(validateBehaviour(behaviour(), GAME_ID).npc_id, NPC_ID);
    assert.throws(() => validateBehaviour(null, GAME_ID), /пустую настройку/);
    assert.throws(() => validateBehaviour(behaviour({ game_id: NPC_ID }), GAME_ID), /другой игры/);
    assert.throws(() => validateBehaviour(behaviour({ status: 'sleeping' }), GAME_ID), /неподдерживаемом/);
    assert.throws(() => validateBehaviour(behaviour({ perception_radius: 61 }), GAME_ID), /радиус/);
    // Слух от сервера может не прийти: настройка остаётся без слуха.
    assert.equal(validateBehaviour(behaviour({ hearing_radius: 999 }), GAME_ID).hearing_radius, 0);
    assert.equal(validateBehaviour(behaviour({ hearing_radius: 4 }), GAME_ID).hearing_radius, 4);
});

test('восприятие и шаг: форма ответа проверяется', () => {
    assert.equal(validatePerception(perception()).available, true);
    assert.throws(() => validatePerception(null), /восприятия/);

    const tokens = perception({ tokens: [{ token_id: TOKEN_ID, display_name: 'Разведчик', grid_x: 1, grid_y: 1, distance: 3 }] });

    assert.equal(validateStep({ status: 'active', decision: { action: 'idle', reason: 'idle_profile' }, perception: tokens }).status, 'active');
    assert.throws(() => validateStep({ status: 'sleeping', decision: {}, perception: perception() }), /шаг автоматики/);

    // Сообщения мастера: отсутствие поля допустимо, неверный тип — нет.
    assert.deepEqual(validateStep({ status: 'active', decision: { action: 'idle' }, perception: perception() }).messages, []);
    assert.deepEqual(validateStep({ status: 'active', decision: { action: 'idle' }, perception: perception(), messages: ['Иди к воротам'] }).messages, ['Иди к воротам']);
    assert.throws(() => validateStep({ status: 'active', decision: { action: 'idle' }, perception: perception(), messages: 'строка' }), /сообщения мастера/);
    assert.throws(() => validateStep({ status: 'active', decision: { action: 'idle' }, perception: perception(), messages: [1] }), /сообщения мастера/);
});

// --- Показ результата в тексте -------------------------------------------- //

test('решение автоматики описывается по-человечески', () => {
    assert.equal(
        describeDecision({ action: 'search_last_known', reason: 'target_not_perceived' }),
        'Ищет цель на последнем известном месте (цель не замечена).'
    );
    assert.equal(describeDecision(null), 'Решение не получено.');
    assert.equal(describeDecision({ action: 'unknown_action' }), 'Действие «unknown_action»');
});

test('сообщения мастера описываются в шаге', () => {
    assert.equal(describeMessages(['Иди к воротам', 'Бди вход']), 'Сообщения мастера: Иди к воротам Бди вход');
    assert.equal(describeMessages([]), '');
    assert.equal(describeMessages(null), '');
});

test('восприятие описывает замеченные токены', () => {
    assert.match(describePerception(perception({ available: false, reason: 'not_placed' })), /НПС не размещён/);
    assert.match(describePerception(perception()), /ничего не замечено/);

    const text = describePerception(perception({
        tokens: [{ token_id: TOKEN_ID, display_name: 'Разведчик', grid_x: 1, grid_y: 2, distance: 3 }]
    }));

    assert.match(text, /замечено 1/);
    assert.match(text, /Разведчик \(1,2\) — 3 гекс/);
    assert.equal(describeStatus('target_lost'), 'Цель потеряна');
});

test('восприятие: слух отличается от зрения', () => {
    const text = describePerception(perception({
        hearing_radius: 10,
        tokens: [{ token_id: TOKEN_ID, display_name: 'Разведчик', grid_x: 1, grid_y: 2, distance: 5, sense: 'hearing' }]
    }));

    assert.match(text, /слышит/);
    assert.match(describeDecision({ action: 'alert', reason: 'intruder_heard', sense: 'hearing' }), /услышан шум/);
});