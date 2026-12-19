// tests/js/games/world-filter.test.mjs

import test from 'node:test';
import assert from 'node:assert/strict';

import { INCOMPATIBLE_WORLD_HINT, normalizeWorldId, worldFilterHint } from '../../../frontend/src/js/features/games/world-filter.js';

test('normalizeWorldId возвращает null для пустого выбора', () => {
    assert.equal(normalizeWorldId(''), null);
    assert.equal(normalizeWorldId('   '), null);
    assert.equal(normalizeWorldId(null), null);
    assert.equal(normalizeWorldId(undefined), null);
});

test('normalizeWorldId сохраняет идентификатор мира', () => {
    assert.equal(normalizeWorldId('  8f14e45f-ea0a-4b3a-9c1d-2e3f4a5b6c7d  '), '8f14e45f-ea0a-4b3a-9c1d-2e3f4a5b6c7d');
});

test('worldFilterHint предлагает действие при 409 о несовместимом мире', () => {
    assert.equal(
        worldFilterHint({ status: 409, message: 'Мир относится к другой игровой системе.' }),
        INCOMPATIBLE_WORLD_HINT
    );
});

test('worldFilterHint молчит для прочих статусов и сообщений', () => {
    assert.equal(worldFilterHint({ status: 404, message: 'Мир относится к другой игровой системе.' }), '');
    assert.equal(worldFilterHint({ status: 409, message: 'Игра приглашения изменилась' }), '');
    assert.equal(worldFilterHint(null), '');
    assert.equal(worldFilterHint({}), '');
});