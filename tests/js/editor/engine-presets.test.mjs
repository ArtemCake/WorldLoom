import test from 'node:test';
import assert from 'node:assert/strict';

import {
    createEnginePreset,
    listEnginePresets
} from '../../../frontend/src/js/features/game-systems/editor/engine-presets.js';

import {
    formatEngineFormula,
    parseEngineFormula
} from '../../../frontend/src/js/features/game-systems/editor/engine-formula-text.js';

import {createRulesBookState} from '../../../frontend/src/js/features/game-systems/book/book-state.js';

test('каталог содержит отдельные редакции и собственную основу', () => {
    assert.deepEqual(
        listEnginePresets().map((item) => item.code),
        [
            'custom',
            'dnd5e_2014_srd51',
            'dnd5e_2024',
            'pf2e_remaster'
        ]
    );
});

test('собственная основа не навязывает показатели готовой системы', () => {
    assert.deepEqual(createEnginePreset('custom'), {
        schema_version: 3,
        calculations: {
            attributes: {},
            derived: {}
        },
        initial_attributes: {}
    });
});

test('каждый профиль имеет начальные значения для всех исходных полей', () => {
    for (const { code } of listEnginePresets()) {
        const profile = createEnginePreset(code);

		assert.ok([3, 4].includes(profile.schema_version), 'Пресет должен использовать поддерживаемую версию профиля');

		if (profile.schema_version === 4) {
		    assert.ok(Object.hasOwn(profile, 'resources'), 'Профиль версии 4 должен содержать раздел ресурсов');
		}

        assert.deepEqual(
            Object.keys(profile.initial_attributes).sort(),
            Object.keys(profile.calculations.attributes).sort()
        );

        for (const [key, definition] of Object.entries(
            profile.calculations.attributes
        )) {
            const value = profile.initial_attributes[key];

            assert.ok(Number.isSafeInteger(value));
            assert.ok(value >= definition.min_value);
            assert.ok(value <= definition.max_value);
        }

        for (const definition of Object.values(
            profile.calculations.derived
        )) {
            assert.deepEqual(
                parseEngineFormula(formatEngineFormula(definition.formula)),
                definition.formula
            );
        }
    }
});

test('изменение копии не меняет шаблон и другую редакцию', () => {
    const edited = createEnginePreset('dnd5e_2014_srd51');
    const otherEdition = createEnginePreset('dnd5e_2024');

    edited.initial_attributes.strength = 18;
    edited.calculations.attributes.strength.label = 'Своя характеристика';
    edited.calculations.derived.strength_modifier.formula.arguments[1] = 4;

    for (const profile of [
        createEnginePreset('dnd5e_2014_srd51'),
        otherEdition
    ]) {
        assert.equal(profile.initial_attributes.strength, 10);
        assert.equal(profile.calculations.attributes.strength.label, 'Сила');
        assert.equal(
            profile.calculations.derived.strength_modifier.formula.arguments[1],
            2
        );
    }
});

test('Remaster строится на рангах владения и не получает формулы D&D', () => {
    const profile = createEnginePreset('pf2e_remaster');

    const attributes = profile.calculations.attributes;
    const derived = profile.calculations.derived;

    assert.equal(profile.schema_version, 4);
    assert.ok(Object.hasOwn(profile, 'resources'));

    // Характеристики Remaster — уже модификаторы, оценка D&D им не нужна.
    for (const code of [
        'strength',
        'dexterity',
        'constitution',
        'intelligence',
        'wisdom',
        'charisma'
    ]) {
        assert.equal(profile.initial_attributes[code], 0);
        assert.ok(!Object.hasOwn(derived, `${code}_modifier`));
    }

    // Владение задаётся рангом и значением сложности, а не признаком D&D.
    assert.ok(Object.hasOwn(attributes, 'rank_perception'));
    assert.ok(Object.hasOwn(attributes, 'rank_class_dc'));
    assert.ok(Object.hasOwn(derived, 'class_dc'));
    assert.ok(Object.hasOwn(derived, 'spell_dc'));
    assert.ok(Object.hasOwn(derived, 'spell_attack_total'));

    // Навык «Общество» появился в Remaster, спасбросков три.
    assert.ok(Object.hasOwn(derived, 'skill_society'));
    assert.ok(!Object.hasOwn(attributes, 'skill_animal_handling_rank'));

    for (const code of ['fortitude', 'reflex', 'will']) {
        assert.ok(Object.hasOwn(derived, `save_${code}`));
    }

    // Состояния дают штрафы к отдельным броскам, «умирает» считается отдельно.
    assert.ok(Object.hasOwn(attributes, 'condition_enfeebled'));
    assert.ok(Object.hasOwn(derived, 'penalty_strength_rolls'));
    assert.ok(Object.hasOwn(derived, 'penalty_dexterity_rolls'));
    assert.ok(Object.hasOwn(derived, 'dying_maximum'));
    assert.ok(Object.hasOwn(derived, 'dying_after_wound'));

    // Ресурсы восстанавливаются ежедневной подготовкой, а не отдыхом D&D.
    assert.deepEqual(profile.resources.focus_points.recovery, {
        daily_preparation: 'full'
    });

    for (const [code, resource] of Object.entries(profile.resources)) {
        assert.deepEqual(
            Object.keys(resource.recovery).filter(
                (event) => event === 'short_rest' || event === 'long_rest'
            ),
            [],
            `Ресурс ${code} не должен восстанавливаться отдыхом D&D`
        );
    }

    // Книга правил заполнена полностью, сетевая глава недоступна.
    assert.equal(Object.keys(profile.rulebook).length, 26);
    assert.equal(profile.rulebook.networks.status, 'unused');
    assert.notEqual(profile.rulebook.concept.fields.premise, undefined);

    // Чужие ключи D&D в основе Remaster отсутствуют.
    for (const code of [
        'proficiency_bonus',
        'passive_perception_base',
        'save_strength_trained',
        'skill_animal_handling_rank'
    ]) {
        assert.ok(!Object.hasOwn(attributes, code));
        assert.ok(!Object.hasOwn(derived, code));
    }
});

test('Remaster содержит экипировку: монеты и предел нагрузки Bulk', () => {
    const profile = createEnginePreset('pf2e_remaster');

    const attributes = profile.calculations.attributes;
    const derived = profile.calculations.derived;

    // Монеты Pathfinder 2e: медь, серебро, золото, платина.
    for (const code of ['coins_copper', 'coins_silver', 'coins_gold', 'coins_platinum']) {
        assert.ok(Object.hasOwn(attributes, code), `Отсутствует поле ${code}`);
        assert.equal(attributes[code].section, 'Экипировка и снаряжение');
    }

    // Свод в золото: 1 зм = 10 см = 100 мм; 1 пм = 10 зм.
    assert.ok(Object.hasOwn(derived, 'money_gold_total'));
    assert.equal(derived.money_gold_total.section, 'Экипировка и снаряжение');

    // Нагрузка: ручной снимок и предел 5 плюс модификатор Силы.
    assert.ok(Object.hasOwn(attributes, 'bulk_carried'));
    assert.equal(attributes.bulk_carried.section, 'Экипировка и снаряжение');
    assert.ok(Object.hasOwn(derived, 'bulk_limit'));
    assert.ok(Object.hasOwn(derived, 'bulk_excess'));

    // Предел нагрузки ссылается на модификатор Силы (attribute, а не оценку D&D).
    const limitFormula = JSON.stringify(derived.bulk_limit.formula);
    assert.ok(limitFormula.includes('attribute.strength'), 'Предел нагрузки должен учитывать Силу');
    assert.ok(!limitFormula.includes('stat.strength_modifier'), 'В Remaster нет производного модификатора Силы');
});

test('D&D 2024 отличается от 2014 истощением и классовыми ресурсами', () => {
    const profile = createEnginePreset('dnd5e_2024');
    const base = createEnginePreset('dnd5e_2014_srd51');

    const attributes = profile.calculations.attributes;
    const derived = profile.calculations.derived;

    assert.equal(profile.schema_version, 4);
    assert.ok(Object.hasOwn(profile, 'resources'));

    // Лимиты счётчиков считаются формулой и не заполняются вручную.
    for (const code of [
        'rage_uses_max',
        'bardic_inspiration_max',
        'ki_points_max',
        'action_surge_max',
        'second_wind_max'
    ]) {
        assert.ok(Object.hasOwn(derived, code));
        assert.ok(!Object.hasOwn(attributes, code));
        assert.ok(Object.hasOwn(base.calculations.attributes, code));
    }

    // Степень истощения меняет броски d20 и скорость.
    assert.ok(Object.hasOwn(attributes, 'exhaustion_level'));
    assert.ok(Object.hasOwn(derived, 'exhaustion_d20_penalty'));
    assert.ok(Object.hasOwn(derived, 'exhaustion_speed_change_ft'));

    // Классовые счётчики редакции 2024 и события их восстановления.
    for (const code of [
        'rage_uses',
        'bardic_inspiration',
        'ki_points',
        'action_surge',
        'second_wind'
    ]) {
        assert.ok(Object.hasOwn(profile.resources, code));
    }

    assert.deepEqual(
        [
            ...new Set(
                Object.values(profile.resources).flatMap(
                    (resource) => Object.keys(resource.recovery)
                )
            )
        ].sort(),
        ['bard_font_of_inspiration', 'long_rest', 'short_rest']
    );

    // Чужие ключи Remaster в основе D&D отсутствуют.
    for (const code of [
        'rank_class_dc',
        'condition_flat_footed',
        'skill_society_rank',
        'penalty_all_rolls'
    ]) {
        assert.ok(!Object.hasOwn(attributes, code));
        assert.ok(!Object.hasOwn(derived, code));
    }

    // Книга правил редакции 2024 переопределена относительно книги 2014.
    assert.equal(Object.keys(profile.rulebook).length, 26);
    assert.equal(profile.rulebook.networks.status, 'unused');
    assert.notDeepEqual(profile.rulebook.rest, base.rulebook.rest);
    assert.notDeepEqual(profile.rulebook.abilities, base.rulebook.abilities);
});

test('неизвестный шаблон отклоняется', () => {
    assert.throws(() => createEnginePreset('missing'));
});
test('D&D 2014 содержит исходные и вычисляемые показатели', () => {
    const profile = createEnginePreset('dnd5e_2014_srd51');

    const attributes = profile.calculations.attributes;
    const derived = profile.calculations.derived;

    assert.equal(Object.keys(attributes).length, 213);
    assert.equal(Object.keys(derived).length, 158);

    const abilities = [
        'strength',
        'dexterity',
        'constitution',
        'intelligence',
        'wisdom',
        'charisma'
    ];

    for (const code of abilities) {
        assert.ok(Object.hasOwn(attributes, code));
        assert.ok(Object.hasOwn(derived, `${code}_modifier`));

        assert.ok(
            Object.hasOwn(attributes, `save_${code}_trained`)
        );

        assert.ok(
            Object.hasOwn(derived, `save_${code}`)
        );
    }

    const skills = [
        'acrobatics',
        'animal_handling',
        'arcana',
        'athletics',
        'deception',
        'history',
        'insight',
        'intimidation',
        'investigation',
        'medicine',
        'nature',
        'perception',
        'performance',
        'persuasion',
        'religion',
        'sleight_of_hand',
        'stealth',
        'survival'
    ];

    for (const code of skills) {
        assert.ok(
            Object.hasOwn(attributes, `skill_${code}_rank`)
        );

        assert.ok(
            Object.hasOwn(derived, `skill_${code}`)
        );

        assert.ok(
            Object.hasOwn(derived, `passive_${code}_base`)
        );
    }

    assert.ok(Object.hasOwn(attributes, 'level'));
    assert.ok(Object.hasOwn(derived, 'proficiency_bonus'));
    assert.ok(Object.hasOwn(derived, 'initiative_base'));

    assert.ok(
        Object.hasOwn(derived, 'armor_class_unarmored_base')
    );
});

// --------------------------------------------------------------------- //
// Отказ применения пресета и повтор успешного сценария (ПР-53, ТЗ §16)
// --------------------------------------------------------------------- //

function ownRules() {
    return {
        schema_version: 3,
        calculations: {
            attributes: {endurance: {label: 'Выносливость', min_value: 1, max_value: 20}},
            derived: {}
        },
        initial_attributes: {endurance: 10}
    };
}

function bookState(overrides = {}) {
    return createRulesBookState({
        document: {
            system: {
                name: 'Пограничье',
                slug: 'borderlands',
                description: 'Правила приключений',
                is_active: true,
                rules_engine_version: '1.0'
            },
            rules: ownRules(),
            origin: null,
            ...overrides
        },
        mode: 'edit',
        revision: 3
    });
}

/**
 * Повторяет обработчик кнопки «применить пресет» в редакторе книги
 * (book-view.js): профиль создаётся до записи в черновик, поэтому отказ
 * не оставляет в черновике неполного содержимого.
 */
function applyPreset(state, code) {
    if (state.read().document.origin !== null) {
        throw new Error(
            'Нельзя заменить связанную основу локальным пресетом без отдельного перехода.'
        );
    }

    const profile = createEnginePreset(code);

    return state.update((draft) => {
        draft.rules = profile;
        draft.origin = null;
    });
}

test('отказ неизвестного пресета оставляет черновик без изменений', () => {
    const state = bookState();
    const before = state.read().document.rules;

    assert.throws(() => applyPreset(state, 'dnd5e_2028'), /Неизвестный стартовый шаблон/);

    assert.deepEqual(state.read().document.rules, before);
    assert.equal(state.read().dirty, false);
});

test('каждая редакция применяется после отказа и даёт полный профиль', () => {
    for (const {code} of listEnginePresets()) {
        const state = bookState();

        assert.throws(() => applyPreset(state, `${code}-недоступна`));
        assert.equal(state.read().dirty, false, `Отказ не должен менять черновик ${code}`);

        assert.equal(applyPreset(state, code), true);

        const rules = state.read().document.rules;

        assert.deepEqual(rules, createEnginePreset(code));
        assert.deepEqual(
            Object.keys(rules.initial_attributes).sort(),
            Object.keys(rules.calculations.attributes).sort(),
            'Начальные значения должны покрывать все исходные показатели'
        );
    }
});

test('локальный пресет не подмешивается к связанной основе', () => {
    const state = bookState({
        origin: {publication: {version_number: 2}, overrides: {}}
    });
    const before = state.read().document;

    assert.throws(() => applyPreset(state, 'custom'), /нельзя заменить связанную основу/i);

    assert.deepEqual(state.read().document, before);
    assert.equal(state.read().dirty, false);
});

test('конфликт сохранения запрещает пресет, повтор после возврата работает', () => {
    const state = bookState();
    const ticket = state.beginSave();

    state.failWrite(ticket, {mustReload: true});

    assert.throws(() => applyPreset(state, 'pf2e_remaster'), /Сначала загрузите/);
    assert.equal(state.read().dirty, false);

    // Возврат редактора: сервер отдал сохранённый черновик, состояние создаётся заново.
    const restored = createRulesBookState({
        document: state.read().document,
        mode: 'edit',
        revision: 4
    });

    assert.equal(applyPreset(restored, 'pf2e_remaster'), true);
    assert.deepEqual(restored.read().document.rules, createEnginePreset('pf2e_remaster'));
});