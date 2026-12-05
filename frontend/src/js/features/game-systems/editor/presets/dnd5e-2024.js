// frontend/src/js/features/game-systems/editor/presets/dnd5e-2024.js

/*
 * Числовой профиль D&D 5e редакции 2024 года.
 *
 * Источник: System Reference Document 5.2 (SRD 5.2),
 * лицензия CC BY 4.0. Правила приведены в объёме SRD,
 * без содержания платных дополнений.
 *
 * Профиль строится на основе редакции 2014 и заменяет только то,
 * что в редакции 2024 отличается: истощение, свойства мастерства
 * оружия, таблицы классовых особенностей и восстановление ресурсов.
 * Разделы, совпадающие с редакцией 2014, намеренно не дублируются.
 */

import {
    op,
    a,
    s,
    number,
    derived,
    flag,
    resource,
    atLeast,
    lookup
} from './preset-dsl.js';
import {createDnd5e2014NumericProfile} from './dnd5e-2014.js';
import {applyDnd2024Rulebook} from './dnd5e-2024-rulebook.js';

const SECTIONS = Object.freeze({
    level: 'Уровень и мастерство',
    combat: 'Бой и перемещение',
    features: 'Особенности',
    effects: 'Состояния и эффекты'
});

const ABILITIES = [
    'strength',
    'dexterity',
    'constitution',
    'intelligence',
    'wisdom',
    'charisma'
];

const SKILLS = [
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

/*
 * Классы редакции 2024, у которых действие «Атака» даёт
 * дополнительные атаки начиная с пятого уровня.
 * Воин получает третью атаку на 11-м и четвёртую на 20-м уровне.
 */
const EXTRA_ATTACK_CLASSES = [
    'barbarian',
    'fighter',
    'monk',
    'paladin',
    'ranger',
    'rogue'
];

// Строки 0–20 соответствуют уровню варвара (SRD 5.2, таблица варвара).
const RAGE_USES = [0, 2, 2, 3, 3, 3, 4, 4, 4, 4, 4, 4, 5, 5, 5, 5, 5, 6, 6, 6, 6];
const RAGE_DAMAGE = [0, 2, 2, 2, 2, 2, 2, 2, 2, 3, 3, 3, 3, 3, 3, 3, 4, 4, 4, 4, 4];
const BARBARIAN_MASTERY = [0, 2, 2, 2, 3, 3, 3, 3, 3, 3, 4, 4, 4, 4, 4, 4, 4, 4, 4, 4, 4];
const BRUTAL_STRIKE_DICE = [0, 0, 0, 0, 0, 0, 0, 0, 0, 1, 1, 1, 1, 1, 1, 1, 1, 2, 2, 2, 2];

// Кость вдохновения барда: d6, d8 с 5-го, d10 с 10-го, d12 с 15-го уровня.
const BARDIC_INSPIRATION_DIE = [6, 6, 6, 6, 6, 8, 8, 8, 8, 8, 10, 10, 10, 10, 10, 12, 12, 12, 12, 12, 12];

// Кость боевых искусств: d6, d8 с 5-го, d10 с 11-го, d12 с 17-го уровня монаха.
const MARTIAL_ARTS_DIE = [0, 6, 6, 6, 6, 8, 8, 8, 8, 8, 8, 10, 10, 10, 10, 10, 10, 12, 12, 12, 12];

// Бонус скорости монаха без доспехов и щита, футы.
const UNARMORED_MOVEMENT = [0, 0, 10, 10, 10, 10, 15, 15, 15, 15, 20, 20, 20, 20, 25, 25, 25, 25, 30, 30, 30];

function classLevel(code) {
    return a(`class_${code}_level`);
}

/*
 * Заменяет исходное поле вычисляемым.
 * Применяется, когда редакция 2024 определяет значение по таблице
 * класса, а редакция 2014 предлагала вводить его вручную.
 */
function replaceAttributeWithDerived(profile, code, label, section, formula, description) {
    if (!Object.hasOwn(profile.calculations.attributes, code)) {
        throw new Error(`Исходное поле пресета не найдено: ${code}`);
    }

    delete profile.calculations.attributes[code];
    delete profile.initial_attributes[code];
    profile.calculations.derived[code] = {label, section, formula, description};
}

// Добавляет слагаемое к уже готовой итоговой формуле.
function addTerm(profile, codes, term, purpose) {
    for (const code of codes) {
        const definition = profile.calculations.derived[code];

        if (!definition) {
            throw new Error(`Формула для «${purpose}» не найдена: ${code}`);
        }

        const {formula} = definition;
        const extendable = formula.operation === 'sum' && formula.arguments.length < 16;

        definition.formula = extendable
            ? op('sum', ...formula.arguments, term)
            : op('sum', formula, term);
    }
}

// Удалённое исходное поле не должно оставаться в ссылках и ресурсах.
function assertNoReference(profile, code) {
    const reference = a(code);

    if (JSON.stringify(profile).includes(`"${reference}"`)) {
        throw new Error(`Удалённое поле всё ещё используется: ${reference}`);
    }
}

/*
 * Истощение редакции 2024.
 *
 * Каждый уровень истощения даёт −2 ко всем проверкам d20 и отнимает
 * 5 футов скорости. Шестой уровень смертелен, долгий отдых снимает
 * один уровень. Пассивные значения не меняются: истощение влияет
 * на бросок, а не на его оценку без броска.
 */
function applyExhaustion(profile) {
    const section = SECTIONS.effects;
    const level = a('exhaustion_level');

    profile.calculations.attributes.exhaustion_level.label = 'Уровни истощения';
    profile.calculations.attributes.exhaustion_level.description = [
        'Правила 2024 года: состояние, а не отдельная характеристика.',
        'Долгий отдых снимает один уровень, шестой уровень смертелен.'
    ].join(' ');

    derived(
        profile,
        'exhaustion_d20_penalty',
        'Штраф истощения к проверкам d20',
        section,
        op('multiply', -2, level),
        'Уже учтён в итогах спасбросков, навыков, атак и инициативы.'
    );

    derived(
        profile,
        'exhaustion_speed_change_ft',
        'Изменение скорости от истощения, футы',
        section,
        op('multiply', -5, level),
        'Отрицательное значение: пять футов за каждый уровень истощения.'
    );

    derived(
        profile,
        'exhaustion_lethal',
        'Истощение смертельно',
        section,
        atLeast(level, 6),
        'Шестой уровень истощения несовместим с жизнью.'
    );

    const penalty = s('exhaustion_d20_penalty');
    const tests = [
        ...ABILITIES.map((code) => `save_${code}_total`),
        ...ABILITIES.map((code) => `spell_${code}_attack`),
        ...SKILLS.map((code) => `skill_${code}_total`),
        'attack_total',
        'initiative_total'
    ];

    addTerm(profile, tests, penalty, 'истощение');
}

/*
 * Свойства мастерства оружия — новая механика редакции 2024.
 * Число видов оружия определяется классом; в SRD 5.2 приведена
 * таблица варвара. Сами свойства (Cleave, Graze, Nick, Push, Sap,
 * Slow, Stagger, Vex) описаны книгой правил и в расчёты не входят.
 */
function applyWeaponMastery(profile) {
    const section = SECTIONS.combat;

    derived(
        profile,
        'barbarian_weapon_mastery_types',
        'Варвар: виды оружия со свойством мастерства',
        section,
        lookup(classLevel('barbarian'), BARBARIAN_MASTERY),
        'Два вида с 1-го уровня, три с 4-го, четыре с 10-го. Один выбор меняется после долгого отдыха.'
    );

    flag(
        profile,
        'weapon_mastery_extra_choice',
        'Дополнительный вид оружия со свойством мастерства по особенности',
        section,
        'Черты и признаки дают свои виды оружия; они складываются с таблицей класса вручную.'
    );
}

function applyBarbarian(profile) {
    const section = SECTIONS.features;
    const barbarian = classLevel('barbarian');

    replaceAttributeWithDerived(
        profile,
        'rage_uses_max',
        'Применения ярости: максимум',
        section,
        lookup(barbarian, RAGE_USES),
        'Два применения с 1-го уровня, три с 3-го, четыре с 6-го, пять с 12-го и шесть с 17-го.'
    );

    const rageUses = profile.resources.rage_uses;

    rageUses.label = 'Применения ярости';
    rageUses.maximum = s('rage_uses_max');
    // Редакция 2024: одно применение возвращается после короткого отдыха.
    rageUses.recovery = {short_rest: 1, long_rest: 'full'};
    rageUses.description = [
        'Короткий отдых возвращает одно применение, долгий — все.',
        'Для неограниченной ярости нужен режим без списания, а не большой максимум.'
    ].join(' ');

    derived(
        profile,
        'rage_damage_bonus',
        'Ярость: бонус к урону силой',
        section,
        lookup(barbarian, RAGE_DAMAGE),
        'Плюс два с 1-го уровня, плюс три с 9-го, плюс четыре с 16-го. Работает только с атаками силой.'
    );

    derived(
        profile,
        'brutal_strike_dice',
        'Жестокий удар: количество костей d10',
        section,
        lookup(barbarian, BRUTAL_STRIKE_DICE),
        'Одна кость с 9-го уровня, две с 17-го. Особенность есть только у варвара.'
    );

    derived(
        profile,
        'barbarian_fast_movement_bonus_ft',
        'Быстрое передвижение варвара, футы',
        section,
        op('multiply', 10, atLeast(barbarian, 5)),
        'Плюс десять футов с 5-го уровня, если не надет тяжёлый доспех.'
    );

    derived(
        profile,
        'persistent_rage_max',
        'Неистовая ярость: применения',
        section,
        atLeast(barbarian, 15),
        'Сброс всех применений ярости при броске инициативы; не чаще раза до долгого отдыха.'
    );

    resource(
        profile,
        'persistent_rage',
        'Неистовая ярость',
        section,
        s('persistent_rage_max'),
        {long_rest: 'full'},
        'full',
        'Возвращает все применения ярости и делает её длящейся десять минут без поддержания.'
    );
}

function applyBard(profile) {
    const section = SECTIONS.features;
    const bard = classLevel('bard');

    replaceAttributeWithDerived(
        profile,
        'bardic_inspiration_max',
        'Вдохновение барда: максимум',
        section,
        op('multiply', atLeast(bard, 1), op('max', 1, s('charisma_modifier'))),
        'Число применений равно модификатору Харизмы, минимум одно. Без уровней барда ресурс равен нулю.'
    );

    profile.resources.bardic_inspiration.maximum = s('bardic_inspiration_max');
    profile.resources.bardic_inspiration.description = [
        'Долгий отдых восстанавливает пул.',
        'Источник вдохновения (5-й уровень барда) возвращает пул после короткого отдыха',
        'и позволяет восстановить одно применение за счёт ячейки заклинания.',
        'Обычный short_rest намеренно не восстанавливает пул всем бардам.'
    ].join(' ');

    derived(
        profile,
        'bardic_inspiration_die',
        'Вдохновение барда: размер кости',
        section,
        lookup(bard, BARDIC_INSPIRATION_DIE),
        'd6, d8 с 5-го уровня, d10 с 10-го, d12 с 15-го. Кость добавляется к броску d20 после провала.'
    );

    derived(
        profile,
        'jack_of_all_trades_bonus',
        'Мастер на все руки: половина мастерства',
        section,
        op('multiply', atLeast(bard, 2), op('floor_div', s('proficiency_bonus'), 2)),
        [
            'Половина бонуса мастерства с округлением вниз, с 2-го уровня барда.',
            'Добавляется к итогу проверки на выбор игрока и только без владения навыком,',
            'поэтому в готовые итоги навыка не включена.'
        ].join(' ')
    );
}

function applyMonk(profile) {
    const section = SECTIONS.features;
    const monk = classLevel('monk');

    /*
     * В редакции 2024 очки ци переименованы в очки фокуса и
     * восстанавливаются после короткого отдыха. Код поля оставлен
     * прежним, чтобы готовые связки и листы не разъехались.
     */
    replaceAttributeWithDerived(
        profile,
        'ki_points_max',
        'Очки фокуса: максимум',
        section,
        op('sum', monk),
        'Равны уровню монаха: одно очко на первом уровне и двадцать на двадцатом.'
    );

    const focus = profile.resources.ki_points;

    focus.label = 'Очки фокуса';
    focus.maximum = s('ki_points_max');
    focus.recovery = {short_rest: 'full', long_rest: 'full'};
    focus.description = [
        'Редакция 2024: очки ци называются очками фокуса.',
        'Все потраченные очки возвращаются после короткого или долгого отдыха.'
    ].join(' ');

    derived(
        profile,
        'martial_arts_die',
        'Боевые искусства: размер кости',
        section,
        lookup(monk, MARTIAL_ARTS_DIE),
        'd6, d8 с 5-го уровня, d10 с 11-го, d12 с 17-го.'
    );

    derived(
        profile,
        'monk_unarmored_movement_bonus_ft',
        'Движение без доспехов монаха, футы',
        section,
        lookup(monk, UNARMORED_MOVEMENT),
        [
            'Бонус действует без доспехов и щита:',
            'плюс десять футов с 2-го уровня, плюс пятнадцать с 6-го,',
            'плюс двадцать с 10-го, плюс двадцать пять с 14-го, плюс тридцать с 18-го.'
        ].join(' ')
    );

    derived(
        profile,
        'monk_deflect_flat_bonus',
        'Отражение атак монаха: постоянная часть',
        section,
        op('sum', monk, s('dexterity_modifier')),
        'Складывается с 1d10; доступно с 3-го уровня. С 13-го уровня отражается урон любого типа.'
    );

    derived(
        profile,
        'monk_slow_fall_reduction_ft',
        'Невесомое падение: снижение урона от падения, футы',
        section,
        op('multiply', 5, monk),
        'Пять футов за каждый уровень монаха.'
    );

    derived(
        profile,
        'monk_focus_save_dc',
        'Сл спасбросков от особенностей монаха',
        section,
        op('sum', 8, s('wisdom_modifier'), s('proficiency_bonus')),
        'Используется оглушающим ударом и прочими особенностями, требующими спасбросок.'
    );

    derived(
        profile,
        'uncanny_metabolism_max',
        'Необычный метаболизм: применения',
        section,
        atLeast(monk, 2),
        [
            'При броске инициативы возвращает все очки фокуса',
            'и восстанавливает хиты костью боевых искусств плюс уровень монаха.'
        ].join(' ')
    );

    resource(
        profile,
        'uncanny_metabolism',
        'Необычный метаболизм',
        section,
        s('uncanny_metabolism_max'),
        {long_rest: 'full'},
        'full',
        'Одно применение до долгого отдыха.'
    );
}

function applyFighter(profile) {
    const section = SECTIONS.features;
    const fighter = classLevel('fighter');

    replaceAttributeWithDerived(
        profile,
        'action_surge_max',
        'Всплеск действий: максимум',
        section,
        op('sum', atLeast(fighter, 2), atLeast(fighter, 17)),
        'Одно применение с 2-го уровня, два применения с 17-го.'
    );

    profile.resources.action_surge.maximum = s('action_surge_max');

    replaceAttributeWithDerived(
        profile,
        'second_wind_max',
        'Второе дыхание: максимум',
        section,
        atLeast(fighter, 1),
        'Одно применение; восстанавливается после короткого или долгого отдыха.'
    );

    profile.resources.second_wind.maximum = s('second_wind_max');

    derived(
        profile,
        'indomitable_max',
        'Непреклонность: применения',
        section,
        op('sum', atLeast(fighter, 9), atLeast(fighter, 13), atLeast(fighter, 17)),
        'Повтор проваленного спасброска: одно применение с 9-го уровня, ещё по одному с 13-го и 17-го.'
    );

    resource(
        profile,
        'indomitable',
        'Непреклонность',
        section,
        s('indomitable_max'),
        {short_rest: 'full', long_rest: 'full'},
        'full',
        'Редакция 2024 возвращает применения после короткого отдыха, а не только после долгого.'
    );
}

/*
 * Количество атак действием «Атака» по таблицам классов.
 * Исходное поле «Атаки действием „Атака“» остаётся ручным:
 * черты, снаряжение и эффекты способны изменить его.
 */
function applyExtraAttack(profile) {
    const section = SECTIONS.combat;
    const terms = [
        1,
        ...EXTRA_ATTACK_CLASSES.map((code) => atLeast(classLevel(code), 5)),
        op('multiply', 2, atLeast(classLevel('fighter'), 11)),
        op('multiply', 3, atLeast(classLevel('fighter'), 20))
    ];

    derived(
        profile,
        'extra_attack_count',
        'Атаки действием «Атака» по таблицам классов',
        section,
        op('max', ...terms),
        'Ожидание только по классам, без черт и снаряжения. Сравните с исходным полём количества атак.'
    );
}

function applySpeed(profile) {
    const section = SECTIONS.combat;

    derived(
        profile,
        'speed_walk_effective_ft',
        'Итоговая скорость ходьбы, футы',
        section,
        op(
            'max',
            0,
            op(
                'sum',
                a('speed_walk_ft'),
                s('barbarian_fast_movement_bonus_ft'),
                s('monk_unarmored_movement_bonus_ft'),
                s('exhaustion_speed_change_ft')
            )
        ),
        'Скорость плюс классовые бонусы и снижение от истощения. Прочие эффекты вносятся в исходное поле.'
    );
}

function applySneakAttack(profile) {
    derived(
        profile,
        'sneak_attack_dice',
        'Скрытая атака: количество костей d6',
        SECTIONS.features,
        op('ceil_div', classLevel('rogue'), 2),
        'Одна кость на 1-м уровне и каждая следующая через уровень, до десяти костей на 19-м.'
    );
}

/*
 * Владения редакции 2024 распределены между происхождением,
 * классом и предысторией. Поля только фиксируют учтённость,
 * сами владения остаются выбором игрока.
 */
function applyOriginProficiencies(profile) {
    const section = SECTIONS.level;

    flag(
        profile,
        'origin_proficiencies_applied',
        'Владения от происхождения учтены',
        section,
        [
            'Редакция 2024: происхождение даёт два навыка, одну черту,',
            'увеличения характеристик и языки; свои навыки даёт класс.'
        ].join(' ')
    );

    number(
        profile,
        'origin_feat_count',
        'Черты происхождения в листе персонажа',
        section,
        0,
        4,
        0,
        'Происхождение даёт одну черту; остальные источники черт учитываются отдельно.'
    );
}

export function createDnd5e2024NumericProfile() {
    const profile = createDnd5e2014NumericProfile();

    applyExhaustion(profile);
    applyWeaponMastery(profile);
    applyBarbarian(profile);
    applyBard(profile);
    applyMonk(profile);
    applyFighter(profile);
    applyExtraAttack(profile);
    applySpeed(profile);
    applySneakAttack(profile);
    applyOriginProficiencies(profile);
    applyDnd2024Rulebook(profile);

    for (const code of ['rage_uses_max', 'bardic_inspiration_max', 'ki_points_max', 'action_surge_max', 'second_wind_max']) {
        assertNoReference(profile, code);
    }

    return profile;
}
