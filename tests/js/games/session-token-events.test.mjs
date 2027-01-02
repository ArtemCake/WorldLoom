// tests/js/games/session-token-events.test.mjs

// Мост событий токенов сессии: уведомление по внутреннему источнику
// (корень панели) и по внешнему (идентификатор сессии из SSE-потока).

import test from 'node:test';
import assert from 'node:assert/strict';

const EVENT_NAME = 'worldloom:session-tokens-changed';
const SESSION_ID = '09addbfa-51bc-49ef-b288-f1f72c8855ab';

// Моки DOM до импорта модуля: модуль читает document и CustomEvent
// только внутри функций, но Element нужен для instanceof при импорте.
const dispatched = [];

globalThis.Element = class Element {
    constructor(dataset = {}) {
        this.dataset = dataset;
    }
};

globalThis.CustomEvent = class CustomEvent {
    constructor(type, init) {
        this.type = type;
        this.detail = init?.detail;
    }
};

globalThis.document = {
    dispatchEvent(event) {
        dispatched.push(event);
        return true;
    },
    addEventListener() {},
};

const { notifySessionTokensChanged, notifySessionTokensChangedFor } =
    await import('../../../frontend/src/js/features/games/sessions/session-token-events.js');

test('notifySessionTokensChangedFor отправляет событие с валидным идентификатором сессии', () => {
    dispatched.length = 0;

    notifySessionTokensChangedFor(SESSION_ID);

    assert.equal(dispatched.length, 1);
    assert.equal(dispatched[0].type, EVENT_NAME);
    assert.deepEqual(dispatched[0].detail, { sessionId: SESSION_ID, source: null });
});

test('notifySessionTokensChangedFor передаёт источник изменения', () => {
    dispatched.length = 0;
    const source = new Element({ sessionId: SESSION_ID });

    notifySessionTokensChangedFor(SESSION_ID, source);

    assert.equal(dispatched.length, 1);
    assert.equal(dispatched[0].detail.source, source);
});

test('notifySessionTokensChangedFor отбрасывает некорректные идентификаторы сессии', () => {
    dispatched.length = 0;

    for (const value of ['', 'не-uuid', null, undefined, 42, {}, SESSION_ID.toUpperCase().slice(0, 8)]) {
        notifySessionTokensChangedFor(value);
    }

    assert.equal(dispatched.length, 0);
});

test('notifySessionTokensChanged читает идентификатор сессии из корня панели', () => {
    dispatched.length = 0;
    const root = new Element({ sessionId: SESSION_ID });

    notifySessionTokensChanged(root);

    assert.equal(dispatched.length, 1);
    assert.equal(dispatched[0].type, EVENT_NAME);
    assert.deepEqual(dispatched[0].detail, { sessionId: SESSION_ID, source: root });
});

test('notifySessionTokensChanged игнорирует корень без корректной сессии', () => {
    dispatched.length = 0;

    notifySessionTokensChanged(new Element({ sessionId: 'плохой-идентификатор' }));
    notifySessionTokensChanged(new Element({}));
    notifySessionTokensChanged({ dataset: { sessionId: SESSION_ID } });

    assert.equal(dispatched.length, 0);
});
