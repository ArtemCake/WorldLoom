// tests/js/games/realtime-client.test.mjs

// SSE-клиент игрового стола: переподключение после обрыва соединения
// и остановка переподключения после явного disconnect().

import test from 'node:test';
import assert from 'node:assert/strict';

const sources = [];

globalThis.EventSource = class EventSource {
    constructor(url, options) {
        this.url = url;
        this.options = options;
        this.closed = false;
        this.onopen = null;
        this.onmessage = null;
        this.onerror = null;
        sources.push(this);
    }

    close() {
        this.closed = true;
    }
};

const { RealtimeClient } = await import('../../../frontend/src/js/features/games/realtime-client.js');

const wait = (ms) => new Promise((resolve) => setTimeout(resolve, ms));

test('обрыв соединения переподключает клиент к потоку событий', async () => {
    sources.length = 0;

    const client = new RealtimeClient('game-1');
    client.connect();

    assert.equal(sources.length, 1);
    assert.equal(sources[0].url, '/games/game-1/events');
    assert.equal(sources[0].options.withCredentials, true);

    sources[0].onerror(new Error('boom'));

    assert.equal(sources[0].closed, true);
    assert.equal(sources.length, 1, 'переподключение отложено, а не выполнено сразу');

    await wait(1300);

    assert.equal(sources.length, 2, 'клиент переподключился после задержки backoff');
    assert.equal(sources[1].closed, false);

    client.disconnect();
});

test('disconnect останавливает переподключение', async () => {
    sources.length = 0;

    const client = new RealtimeClient('game-2');
    client.connect();

    client.disconnect();

    assert.equal(sources[0].closed, true);

    sources[0].onerror(new Error('boom'));
    await wait(1300);

    assert.equal(sources.length, 1, 'после disconnect новые соединения не создаются');
});

test('onopen сбрасывает задержку переподключения', () => {
    sources.length = 0;

    const client = new RealtimeClient('game-3');
    client.connect();
    client.reconnectDelay = 16000;

    sources[0].onopen();

    assert.equal(client.reconnectDelay, 1000);

    client.disconnect();
});
