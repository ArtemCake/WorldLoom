// tests/js/worlds/worlds-values.test.mjs

// Чистая логика страницы «Миры»: валидация названия, кода и описания мира,
// проверка видимости и сборка payload для создания и правки карточки.

import test from 'node:test';
import assert from 'node:assert/strict';

import {
    WORLD_DESCRIPTION_MAX_LENGTH,
    WORLD_NAME_MAX_LENGTH,
    WORLD_SLUG_MAX_LENGTH,
    buildWorldCreatePayload,
    buildWorldUpdatePayload,
    validateVisibility,
    validateWorldDescription,
    validateWorldForm,
    validateWorldName,
    validateWorldSlug,
    visibilityLabel
} from '../../../frontend/src/js/features/worlds/worlds-values.js';

test('validateWorldName обрезает пробелы и принимает корректное название', () => {
    assert.equal(validateWorldName('  Забытые королевства  '), 'Забытые королевства');
    assert.equal(validateWorldName('А'), 'А');
});

test('validateWorldName отклоняет пустое и слишком длинное название', () => {
    assert.throws(() => validateWorldName(''), /Укажите название мира/);
    assert.throws(() => validateWorldName('   '), /Укажите название мира/);
    assert.throws(() => validateWorldName(null), /Укажите название мира/);
    assert.throws(
        () => validateWorldName('я'.repeat(WORLD_NAME_MAX_LENGTH + 1)),
        /не более 100 символов/
    );
});

test('validateWorldSlug принимает корректный код и обрезает пробелы', () => {
    assert.equal(validateWorldSlug('  forgotten-realms  '), 'forgotten-realms');
    assert.equal(validateWorldSlug('world_2'), 'world_2');
    assert.equal(validateWorldSlug('a'), 'a');
});

test('validateWorldSlug отклоняет пустой, длинный и невалидный код', () => {
    assert.throws(() => validateWorldSlug(''), /Укажите код мира/);
    assert.throws(() => validateWorldSlug('   '), /Укажите код мира/);
    assert.throws(
        () => validateWorldSlug('я'.repeat(WORLD_SLUG_MAX_LENGTH + 1)),
        /не более 100 символов/
    );
    assert.throws(() => validateWorldSlug('Forgotten'), /строчные латинские/);
    assert.throws(() => validateWorldSlug('-world'), /строчные латинские/);
    assert.throws(() => validateWorldSlug('world-'), /строчные латинские/);
    assert.throws(() => validateWorldSlug('wor ld'), /строчные латинские/);
    assert.throws(() => validateWorldSlug('wor--ld'), /строчные латинские/);
});

test('validateWorldDescription возвращает null для пустого описания и обрезает пробелы', () => {
    assert.equal(validateWorldDescription(''), null);
    assert.equal(validateWorldDescription('   '), null);
    assert.equal(validateWorldDescription(null), null);
    assert.equal(validateWorldDescription('  мир туманов  '), 'мир туманов');
    assert.throws(
        () => validateWorldDescription('я'.repeat(WORLD_DESCRIPTION_MAX_LENGTH + 1)),
        /не более 2000 символов/
    );
});

test('validateVisibility принимает три допустимые области и отклоняет прочие', () => {
    assert.equal(validateVisibility('private'), 'private');
    assert.equal(validateVisibility('limited'), 'limited');
    assert.equal(validateVisibility('public'), 'public');
    assert.equal(validateVisibility(undefined), 'private');
    assert.throws(() => validateVisibility('secret'), /допустимую видимость/);
});

test('visibilityLabel даёт человеческие подписи', () => {
    assert.equal(visibilityLabel('private'), 'Личная');
    assert.equal(visibilityLabel('limited'), 'Ограниченная');
    assert.equal(visibilityLabel('public'), 'Публичная');
    assert.equal(visibilityLabel('unknown'), 'unknown');
});

test('validateWorldForm собирает и валидирует общие поля', () => {
    const form = validateWorldForm({ name: ' Мир ', slug: 'mir', description: '  туманы  ' });

    assert.deepEqual(form, { name: 'Мир', slug: 'mir', description: 'туманы' });
    assert.throws(() => validateWorldForm({ name: '', slug: 'mir', description: '' }), /Укажите название мира/);
});

test('buildWorldCreatePayload собирает полный контракт', () => {
    const payload = buildWorldCreatePayload(
        { name: ' Мир ', slug: 'mir', description: '  туманы  ' },
        'sys-1',
        'public'
    );

    assert.deepEqual(payload, {
        name: 'Мир',
        slug: 'mir',
        description: 'туманы',
        system_id: 'sys-1',
        visibility_scope: 'public'
    });
});

test('buildWorldCreatePayload допускает отсутствие системы и пустое описание', () => {
    const payload = buildWorldCreatePayload({ name: 'Мир', slug: 'mir', description: '' }, '', 'private');

    assert.equal(payload.system_id, null);
    assert.equal(payload.description, null);
    assert.equal(payload.visibility_scope, 'private');
});

test('buildWorldUpdatePayload отправляет только изменённые поля', () => {
    const current = { name: 'Мир', slug: 'mir', description: 'туманы', system_id: 'sys-1', visibility_scope: 'private' };
    const payload = buildWorldUpdatePayload(
        { name: 'Новый мир', slug: 'mir', description: 'туманы', system_id: 'sys-1', visibility_scope: 'private' },
        current,
        'sys-1',
        'private',
        false
    );

    assert.deepEqual(payload, { name: 'Новый мир' });
});

test('buildWorldUpdatePayload возвращает пустой объект, когда ничего не изменилось', () => {
    const current = { name: 'Мир', slug: 'mir', description: null, system_id: null, visibility_scope: 'private' };
    const payload = buildWorldUpdatePayload(
        { name: 'Мир', slug: 'mir', description: '', system_id: null, visibility_scope: 'private' },
        current,
        null,
        'private',
        false
    );

    assert.deepEqual(payload, {});
});

test('buildWorldUpdatePayload снимает привязку системы через clear_system', () => {
    const current = { name: 'Мир', slug: 'mir', description: null, system_id: 'sys-1', visibility_scope: 'private' };
    const payload = buildWorldUpdatePayload(
        { name: 'Мир', slug: 'mir', description: '', system_id: null, visibility_scope: 'private' },
        current,
        '',
        'private',
        true
    );

    assert.deepEqual(payload, { clear_system: true });
});

test('buildWorldUpdatePayload меняет систему и видимость', () => {
    const current = { name: 'Мир', slug: 'mir', description: null, system_id: 'sys-1', visibility_scope: 'private' };
    const payload = buildWorldUpdatePayload(
        { name: 'Мир', slug: 'mir', description: '', system_id: 'sys-2', visibility_scope: 'public' },
        current,
        'sys-2',
        'public',
        false
    );

    assert.deepEqual(payload, { system_id: 'sys-2', visibility_scope: 'public' });
});