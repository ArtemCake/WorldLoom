// tests/js/characters/characters-values.test.mjs

// Чистая логика страницы «Мои персонажи»: проверка имён, группировка
// определений по разделам, разбор значений характеристик и сборка запросов
// на изменение состояния и копирование шаблона в игру.

import test from 'node:test';
import assert from 'node:assert/strict';

import {
    CHARACTER_NAME_MAX_LENGTH,
    OTHER_SECTION,
    VERSION_NOTE_MAX_LENGTH,
    buildSheetCopyPayload,
    buildStateChanges,
    compatibleGames,
    groupDefinitionsBySection,
    parseAttributeValue,
    validateCharacterName,
    validateVersionNote
} from '../../../frontend/src/js/features/characters/characters-values.js';

function integerDefinition(overrides = {}) {
    return {
        label: 'Сила',
        section: 'Характеристики',
        field_type: 'integer',
        min_value: 1,
        max_value: 30,
        choices: [],
        ...overrides
    };
}

function choiceDefinition(overrides = {}) {
    return {
        label: 'Мировоззрение',
        section: 'Черты',
        field_type: 'choice',
        min_value: 0,
        max_value: 2,
        choices: [
            { value: 0, label: 'Доброе' },
            { value: 1, label: 'Нейтральное' },
            { value: 2, label: 'Злое' }
        ],
        ...overrides
    };
}

test('validateCharacterName обрезает пробелы и принимает корректное имя', () => {
    assert.equal(validateCharacterName('  Торвар  '), 'Торвар');
    assert.equal(validateCharacterName('А'), 'А');
});

test('validateCharacterName отклоняет пустое и слишком длинное имя', () => {
    assert.throws(() => validateCharacterName(''), /Укажите имя персонажа/);
    assert.throws(() => validateCharacterName('   '), /Укажите имя персонажа/);
    assert.throws(() => validateCharacterName(null), /Укажите имя персонажа/);
    assert.throws(
        () => validateCharacterName('я'.repeat(CHARACTER_NAME_MAX_LENGTH + 1)),
        /не более 100 символов/
    );
});

test('validateVersionNote возвращает null для пустой заметки и обрезает пробелы', () => {
    assert.equal(validateVersionNote(''), null);
    assert.equal(validateVersionNote('   '), null);
    assert.equal(validateVersionNote('  версия  '), 'версия');
    assert.throws(
        () => validateVersionNote('я'.repeat(VERSION_NOTE_MAX_LENGTH + 1)),
        /не более 200 символов/
    );
});

test('groupDefinitionsBySection группирует по разделам и сохраняет порядок', () => {
    const groups = groupDefinitionsBySection({
        strength: integerDefinition({ section: 'Характеристики' }),
        agility: integerDefinition({ label: 'Ловкость', section: 'Характеристики' }),
        alignment: choiceDefinition(),
        lucky: integerDefinition({ label: 'Удача', section: '' })
    });

    assert.equal(groups.length, 3);
    assert.deepEqual(
        groups.map((group) => group.section),
        ['Характеристики', 'Черты', OTHER_SECTION]
    );
    assert.deepEqual(groups[0].entries.map((entry) => entry.code), ['strength', 'agility']);
    assert.equal(groups[1].entries[0].code, 'alignment');
    assert.equal(groups[2].entries[0].code, 'lucky');
});

test('groupDefinitionsBySection на пустом входе возвращает пустой список', () => {
    assert.deepEqual(groupDefinitionsBySection({}), []);
    assert.deepEqual(groupDefinitionsBySection(null), []);
});

test('parseAttributeValue принимает целые в диапазоне определения', () => {
    assert.equal(parseAttributeValue(integerDefinition(), '15'), 15);
    assert.equal(parseAttributeValue(integerDefinition(), ' 1 '), 1);
    assert.equal(parseAttributeValue(integerDefinition({ min_value: -10, max_value: 10 }), '-7'), -7);
});

test('parseAttributeValue отклоняет нецелые и внедиапазонные значения', () => {
    assert.throws(() => parseAttributeValue(integerDefinition(), '1.5'), /целое число/);
    assert.throws(() => parseAttributeValue(integerDefinition(), 'abc'), /целое число/);
    assert.throws(() => parseAttributeValue(integerDefinition(), ''), /целое число/);
    assert.throws(() => parseAttributeValue(integerDefinition(), '0'), /диапазон от 1 до 30/);
    assert.throws(() => parseAttributeValue(integerDefinition(), '31'), /диапазон от 1 до 30/);
});

test('parseAttributeValue проверяет принадлежность варианту для choice', () => {
    assert.equal(parseAttributeValue(choiceDefinition(), '2'), 2);
    assert.throws(() => parseAttributeValue(choiceDefinition(), '3'), /среди разрешённых вариантов/);
});

test('buildStateChanges возвращает только изменившиеся значения', () => {
    const definitions = {
        strength: integerDefinition(),
        agility: integerDefinition({ label: 'Ловкость' })
    };
    const current = { strength: 15, agility: 12 };
    const form = { strength: '16', agility: '12' };

    assert.deepEqual(buildStateChanges(definitions, current, form), { attributes: { strength: 16 } });
});

test('buildStateChanges возвращает null, когда ничего не изменилось', () => {
    const definitions = { strength: integerDefinition() };
    const current = { strength: 15 };
    const form = { strength: '15' };

    assert.equal(buildStateChanges(definitions, current, form), null);
});

test('buildStateChanges передаёт choice значением из списка', () => {
    const definitions = { alignment: choiceDefinition() };
    const current = { alignment: 0 };
    const form = { alignment: '2' };

    assert.deepEqual(buildStateChanges(definitions, current, form), { attributes: { alignment: 2 } });
});

test('buildStateChanges бросает ошибку при пропущенном поле и при невалидном значении', () => {
    const definitions = { strength: integerDefinition() };

    assert.throws(
        () => buildStateChanges(definitions, { strength: 15 }, {}),
        /Не найдено поле для характеристики «Сила»/
    );
    assert.throws(
        () => buildStateChanges(definitions, { strength: 15 }, { strength: '99' }),
        /диапазон от 1 до 30/
    );
});

test('buildSheetCopyPayload собирает полный контракт с заметкой', () => {
    const payload = buildSheetCopyPayload('char-1', 3, 'pub-9', 'game-5', '  первая версия  ');

    assert.deepEqual(payload, {
        character_id: 'char-1',
        game_id: 'game-5',
        expected_character_revision: 3,
        expected_rules_version_id: 'pub-9',
        version_note: 'первая версия'
    });
});

test('buildSheetCopyPayload требует игру и допускает пустую заметку', () => {
    assert.throws(() => buildSheetCopyPayload('char-1', 1, 'pub-9', '', null), /Выберите игру/);

    const payload = buildSheetCopyPayload('char-1', 1, 'pub-9', 'game-5', '');

    assert.equal(payload.version_note, null);
});

test('compatibleGames оставляет игры с той же публикацией правил', () => {
    const games = [
        { id: 'g1', rules_version_id: 'pub-9' },
        { id: 'g2', rules_version_id: 'pub-10' },
        { id: 'g3', rules_version_id: null }
    ];

    assert.deepEqual(compatibleGames(games, 'pub-9').map((game) => game.id), ['g1']);
    assert.deepEqual(compatibleGames(games, null), []);
    assert.deepEqual(compatibleGames(null, 'pub-9'), []);
});