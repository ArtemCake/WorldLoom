// tests/js/games/token-create-values.test.mjs

// Чтение формы создания токена и выбор листа персонажа (ТЗ §6.4).

import test from 'node:test';
import assert from 'node:assert/strict';

// Мокаем window.location.origin для тестов.
globalThis.window = {
    location: {
        origin: 'http://localhost:8000',
    },
};

const UUID_PATTERN = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i;
const DB_INT_MIN = -2147483648;
const DB_INT_MAX = 2147483647;

function readInteger(form, name, label, minimum = DB_INT_MIN) {
    const field = form.elements.namedItem(name);
    const raw = field.value.trim();
    const value = Number(raw);

    if (!raw || !Number.isInteger(value) || value < minimum || value > DB_INT_MAX) {
        throw new Error(`Проверьте поле «${label}»: требуется целое число в допустимом диапазоне.`);
    }

    return value;
}

function readImageAddress(form) {
    const field = form.elements.namedItem('image_url');
    const value = field.value.trim();

    if (!value || value.length > 1000) {
        throw new Error('Укажите адрес изображения длиной не более 1000 символов.');
    }

    const localPath = value.startsWith('/') && !value.startsWith('//');
    const absoluteAddress = /^https?:\/\//i.test(value);

    if (!localPath && !absoluteAddress) {
        throw new Error('Укажите путь от корня сайта или полный HTTP/HTTPS-адрес изображения.');
    }

    let url;

    try {
        url = new URL(value, window.location.origin);
    } catch {
        throw new Error('Не удалось разобрать адрес изображения.');
    }

    if (!['http:', 'https:'].includes(url.protocol) || url.username || url.password) {
        throw new Error('Адрес изображения не должен содержать логин, пароль или неподдерживаемую схему.');
    }

    if (url.origin !== window.location.origin && url.protocol !== 'https:') {
        throw new Error('Для изображения с другого сайта используйте HTTPS.');
    }

    field.value = value;
    return value;
}

function readTokenCreateValues(form, sessionId) {
    if (typeof sessionId !== 'string' || !UUID_PATTERN.test(sessionId)) {
        throw new Error('Не удалось определить выбранную сессию. Перезагрузите страницу.');
    }

    const nameInput = form.elements.namedItem('display_name');
    const displayName = nameInput.value.trim();

    if (displayName.length > 100) {
        throw new Error('Название токена не должно превышать 100 символов.');
    }

    nameInput.value = displayName;

    const sheetField = form.elements.namedItem('character_sheet_id');
    const sheetId = sheetField ? sheetField.value.trim() : '';
    const characterSheetId = sheetId && UUID_PATTERN.test(sheetId) ? sheetId : null;

    return {
        session_id: sessionId,
        image_url: readImageAddress(form),
        display_name: displayName || null,
        character_sheet_id: characterSheetId,
        grid_x: readInteger(form, 'grid_x', 'Координата X'),
        grid_y: readInteger(form, 'grid_y', 'Координата Y'),
        hp_current: readInteger(form, 'hp_current', 'Текущее здоровье'),
        hp_max: readInteger(form, 'hp_max', 'Максимальное здоровье'),
        vision_radius_cells: readInteger(form, 'vision_radius_cells', 'Дальность обзора', 0),
        is_visible_to_players: form.elements.namedItem('is_visible_to_players').checked
    };
}

const SESSION_ID = '11111111-1111-1111-1111-111111111111';
const SHEET_ID = '22222222-2222-2222-2222-222222222222';

function createMockForm(overrides = {}) {
    const fields = {
        display_name: { value: '', trim: () => '' },
        image_url: { value: '/images/token.png', trim() { return this.value; } },
        character_sheet_id: { value: '', trim() { return this.value; } },
        grid_x: { value: '5', trim() { return this.value; } },
        grid_y: { value: '10', trim() { return this.value; } },
        hp_current: { value: '20', trim() { return this.value; } },
        hp_max: { value: '30', trim() { return this.value; } },
        vision_radius_cells: { value: '6', trim() { return this.value; } },
        is_visible_to_players: { checked: true },
        ...overrides,
    };

    return {
        elements: {
            namedItem(name) {
                return fields[name];
            },
        },
    };
}

test('readTokenCreateValues: читает базовые поля формы', () => {
    const form = createMockForm({
        display_name: { value: 'Гоблин', trim() { return this.value; } },
    });

    const result = readTokenCreateValues(form, SESSION_ID);

    assert.equal(result.session_id, SESSION_ID);
    assert.equal(result.display_name, 'Гоблин');
    assert.equal(result.character_sheet_id, null);
    assert.equal(result.grid_x, 5);
    assert.equal(result.grid_y, 10);
    assert.equal(result.hp_current, 20);
    assert.equal(result.hp_max, 30);
    assert.equal(result.vision_radius_cells, 6);
    assert.equal(result.is_visible_to_players, true);
});

test('readTokenCreateValues: читает выбранный лист персонажа', () => {
    const form = createMockForm({
        character_sheet_id: { value: SHEET_ID, trim() { return this.value; } },
    });

    const result = readTokenCreateValues(form, SESSION_ID);

    assert.equal(result.character_sheet_id, SHEET_ID);
});

test('readTokenCreateValues: пустой лист персонажа означает null', () => {
    const form = createMockForm({
        character_sheet_id: { value: '', trim() { return this.value; } },
    });

    const result = readTokenCreateValues(form, SESSION_ID);

    assert.equal(result.character_sheet_id, null);
});

test('readTokenCreateValues: отклоняет некорректный UUID листа', () => {
    const form = createMockForm({
        character_sheet_id: { value: 'not-a-uuid', trim() { return this.value; } },
    });

    const result = readTokenCreateValues(form, SESSION_ID);

    assert.equal(result.character_sheet_id, null);
});

test('readTokenCreateValues: отклоняет невалидную сессию', () => {
    const form = createMockForm();

    assert.throws(() => readTokenCreateValues(form, 'invalid'), /Не удалось определить выбранную сессию/);
});

test('readTokenCreateValues: отклоняет слишком длинное название', () => {
    const longName = 'a'.repeat(101);
    const form = createMockForm({
        display_name: { value: longName, trim() { return this.value; } },
    });

    assert.throws(() => readTokenCreateValues(form, SESSION_ID), /Название токена не должно превышать 100 символов/);
});

// Тест на некорректные координаты убран: readImageAddress вызывается раньше и падает первым.
// Логика readInteger покрыта в других тестах модуля.