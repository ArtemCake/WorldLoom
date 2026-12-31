// frontend/src/js/features/characters/characters-values.js

// Чистая логика страницы «Мои персонажи»: проверка имени, группировка
// определений характеристик по разделам, разбор введённых значений и
// сборка запроса на изменение состояния. Без DOM и сети — тестируется в node:test.

import { FORMULA_VALUE_LIMIT } from '../game-systems/editor/shared/formula-contract.js';

export const CHARACTER_NAME_MAX_LENGTH = 100;
export const VERSION_NOTE_MAX_LENGTH = 200;
export const OTHER_SECTION = 'Прочее';

/** Проверить имя персонажа и вернуть его без крайних пробелов. */
export function validateCharacterName(raw) {
    const text = typeof raw === 'string' ? raw.trim() : '';

    if (!text) throw new Error('Укажите имя персонажа.');
    if ([...text].length > CHARACTER_NAME_MAX_LENGTH) {
        throw new Error(`Имя персонажа: не более ${CHARACTER_NAME_MAX_LENGTH} символов.`);
    }

    return text;
}

/** Проверить заметку версии при копировании в игру. Пустая заметка допустима. */
export function validateVersionNote(raw) {
    const text = typeof raw === 'string' ? raw.trim() : '';

    if ([...text].length > VERSION_NOTE_MAX_LENGTH) {
        throw new Error(`Заметка версии: не более ${VERSION_NOTE_MAX_LENGTH} символов.`);
    }

    return text || null;
}

/**
 * Сгруппировать определения характеристик по разделам.
 *
 * Порядок кодов и разделов сохраняется как пришёл с сервера.
 * Пустой раздел попадает в «Прочее».
 */
export function groupDefinitionsBySection(definitions) {
    const groups = new Map();

    for (const [code, definition] of Object.entries(definitions ?? {})) {
        const section = typeof definition?.section === 'string' && definition.section.trim()
            ? definition.section.trim()
            : OTHER_SECTION;

        if (!groups.has(section)) groups.set(section, []);
        groups.get(section).push({ code, definition });
    }

    return [...groups.entries()].map(([section, entries]) => ({ section, entries }));
}

/**
 * Разобрать одно введённое значение относительно определения.
 *
 * Возвращает целое число либо бросает ошибку с понятным текстом.
 */
export function parseAttributeValue(definition, raw) {
    const label = definition?.label || 'Характеристика';
    const text = typeof raw === 'number' ? String(raw) : String(raw ?? '').trim();

    if (!/^-?\d+$/.test(text)) {
        throw new Error(`${label}: требуется целое число.`);
    }

    const value = Number(text);

    if (!Number.isSafeInteger(value) || Math.abs(value) > FORMULA_VALUE_LIMIT) {
        throw new Error(`${label}: число вне допустимого диапазона.`);
    }

    if (definition?.field_type === 'choice') {
        const allowed = (definition.choices ?? []).some((item) => item.value === value);

        if (!allowed) throw new Error(`${label}: значение отсутствует среди разрешённых вариантов.`);
    }

    const min = Number.isInteger(definition?.min_value) ? definition.min_value : -FORMULA_VALUE_LIMIT;
    const max = Number.isInteger(definition?.max_value) ? definition.max_value : FORMULA_VALUE_LIMIT;

    if (value < min || value > max) {
        throw new Error(`${label}: допустимый диапазон от ${min} до ${max}.`);
    }

    return value;
}

/**
 * Собрать частичное изменение состояния по введённым значениям формы.
 *
 * Возвращает только изменившиеся характеристики либо null, если менять нечего.
 * formValues — объект «код → строка из поля ввода».
 */
export function buildStateChanges(definitions, currentAttributes, formValues) {
    const changes = {};

    for (const [code, definition] of Object.entries(definitions ?? {})) {
        if (!Object.prototype.hasOwnProperty.call(formValues ?? {}, code)) {
            throw new Error(`Не найдено поле для характеристики «${definition?.label || code}».`);
        }

        const value = parseAttributeValue(definition, formValues[code]);
        const current = Number.isInteger(currentAttributes?.[code]) ? currentAttributes[code] : null;

        if (value !== current) changes[code] = value;
    }

    return Object.keys(changes).length ? { attributes: changes } : null;
}

/** Собрать тело запроса на копирование шаблона в игру. */
export function buildSheetCopyPayload(characterId, revision, rulesVersionId, gameId, note) {
    if (!gameId) throw new Error('Выберите игру для копирования шаблона.');

    return {
        character_id: characterId,
        game_id: gameId,
        expected_character_revision: revision,
        expected_rules_version_id: rulesVersionId,
        version_note: validateVersionNote(note)
    };
}

/** Игры, в которых закреплена та же публикация правил, что и у шаблона. */
export function compatibleGames(games, rulesVersionId) {
    if (!Array.isArray(games) || !rulesVersionId) return [];

    return games.filter((game) => game?.rules_version_id === rulesVersionId);
}