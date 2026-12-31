// frontend/src/js/features/game-systems/editor/presets/pf2e-remaster.js

/*
 * Числовой профиль Pathfinder 2e в редакции Remaster.
 *
 * Математическая основа открыта в ORC License, поэтому здесь
 * воспроизводится именно числовая модель системы: модификаторы
 * характеристик, ранги владения, бонус по уровню, классы сложности,
 * хиты и числовые состояния.
 *
 * Оценок характеристик D&D и их формул здесь нет: Pathfinder 2e
 * оперирует сразу модификаторами, а не значениями 3–20.
 */

import {
    op,
    a,
    s,
    number,
    choice,
    derived,
    flag,
    resource,
    choose
} from './preset-dsl.js';
import {applyPathfinderRemasterRulebook} from './pf2e-remaster-rulebook.js';

const SECTIONS = Object.freeze({
    creation: 'Создание персонажа',
    level: 'Уровень и мастерство',
    skills: 'Навыки',
    combat: 'Бой и перемещение',
    defense: 'Защита',
    damage: 'Урон и последствия',
    resources: 'Хиты и ресурсы',
    features: 'Особенности',
    powers: 'Магия и особые силы',
    effects: 'Состояния и эффекты',
    equipment: 'Экипировка и снаряжение'
});

const ABILITIES = [
    ['strength', 'Сила'],
    ['dexterity', 'Ловкость'],
    ['constitution', 'Телосложение'],
    ['intelligence', 'Интеллект'],
    ['wisdom', 'Мудрость'],
    ['charisma', 'Харизма']
];

// Код, название и характеристика, задающая штраф состояния для навыка.
const SKILLS = [
    ['acrobatics', 'Акробатика', 'dexterity'],
    ['arcana', 'Магия', 'intelligence'],
    ['athletics', 'Атлетика', 'strength'],
    ['crafting', 'Ремесло', 'intelligence'],
    ['deception', 'Обман', 'charisma'],
    ['diplomacy', 'Дипломатия', 'charisma'],
    ['intimidation', 'Запугивание', 'charisma'],
    ['lore', 'Знание', 'intelligence'],
    ['medicine', 'Медицина', 'wisdom'],
    ['nature', 'Природа', 'wisdom'],
    ['occultism', 'Оккультизм', 'charisma'],
    ['performance', 'Выступление', 'charisma'],
    ['religion', 'Религия', 'wisdom'],
    ['society', 'Общество', 'intelligence'],
    ['stealth', 'Скрытность', 'dexterity'],
    ['survival', 'Выживание', 'wisdom'],
    ['thievery', 'Воровство', 'dexterity']
];

const RANKS = [
    [0, 'Не обучен'],
    [1, 'Обучен'],
    [2, 'Эксперт'],
    [3, 'Мастер'],
    [4, 'Легендарный']
];

const GROUP_PENALTY = Object.freeze({
    strength: 'penalty_strength_rolls',
    dexterity: 'penalty_dexterity_rolls',
    intelligence: 'penalty_mental_rolls',
    wisdom: 'penalty_mental_rolls',
    charisma: 'penalty_mental_rolls'
});

// Ранг владения: без обучения — ноль, далее уровень и плюс два за каждую ступень.
function proficiency(rank, level) {
    return op(
        'sum',
        op('multiply', op('min', 1, rank), level),
        op('multiply', 2, op('max', 0, op('subtract', rank, 1)))
    );
}

/*
 * Тот же ранг для бросков атаки, Восприятия и КД:
 * там «не обучен» означает «уровень минус два», а не ноль.
 */
function proficiencyWithUntrained(rank, level) {
    return op(
        'sum',
        level,
        op('multiply', 2, op('max', 0, op('subtract', rank, 1))),
        op('multiply', -2, op('subtract', 1, op('min', 1, rank)))
    );
}

function abilityChoices() {
    return ABILITIES.map(([code, label], index) => [index, label]);
}

function abilityReferences() {
    return ABILITIES.map(([code]) => a(code));
}

function applyAbilities(profile) {
    const section = SECTIONS.creation;

    for (const [code, label] of ABILITIES) {
        number(profile, code, `${label}: модификатор`, section, -5, 12, 0,
            'Pathfinder 2e оперирует модификаторами; магические предметы изменяют само это значение.');
    }

    number(profile, 'level', 'Уровень персонажа', SECTIONS.level, 1, 20, 1,
        'Определяет бонус владения и большинство сложностей.');
}

/*
 * Числовые состояния Pathfinder 2e.
 * Значение состояния всегда положительное, в формулы штраф входит со знаком минус.
 */
function applyConditions(profile) {
    const section = SECTIONS.effects;

    const conditions = [
        ['enfeebled', 'Обессилен', 'Вычитается из всех бросков и сложностей на Силу.'],
        ['clumsy', 'Неуклюж', 'Вычитается из бросков на Ловкость, Рефлексов и из КД.'],
        ['stupefied', 'Оцепенел', 'Вычитается из бросков на Интеллект, Мудрость и Харизму.'],
        ['drained', 'Истощён', 'Вычитается из всех бросков и снижает максимум хитов.'],
        ['sickened', 'Тошнота', 'Вычитается из атаки, урона, проверок, спасбросков и сложностей.'],
        ['dying', 'Умирает', 'Смерть наступает при значении, равном порогу смерти.'],
        ['wounded', 'Ранен', 'Увеличивает значение «умирает» при повторной потере сознания.'],
        ['doomed', 'Обречён', 'Снижает порог смерти.'],
        ['unconscious', 'Без сознания', 'Значение 10 — глубокое бессознательное состояние.']
    ];

    for (const [code, label, note] of conditions) {
        number(profile, `condition_${code}`, label, section, 0, 10, 0, note);
    }

    derived(profile, 'penalty_all_rolls', 'Штраф ко всем броскам', section,
        op('multiply', -1, op('sum', a('condition_drained'), a('condition_sickened'))),
        'Истощение и тошнота действуют на все броски без исключения.');

    const groups = [
        ['strength', 'condition_enfeebled', 'Силы'],
        ['dexterity', 'condition_clumsy', 'Ловкости'],
        ['mental', 'condition_stupefied', 'ментальных характеристик']
    ];

    for (const [group, condition, label] of groups) {
        derived(profile, `penalty_${group}_rolls`, `Штраф к броскам: ${label}`, section,
            op('sum', s('penalty_all_rolls'), op('multiply', -1, a(condition))),
            'Общий штраф плюс состояние, привязанное к этой группе характеристик.');
    }

    derived(profile, 'hit_points_condition_change', 'Изменение максимума хитов от состояний', section,
        op('multiply', -1, a('condition_drained')),
        'Истощение снижает максимум хитов на своё значение.');

    flag(profile, 'condition_flat_footed', 'Застал врасплох', section,
        'Pathfinder 2e: состояние даёт минус два к КД.');
}

function applyRanks(profile) {
    const section = SECTIONS.level;

    const ranks = [
        ['perception', 'Восприятие'],
        ['fortitude', 'Стойкость'],
        ['reflex', 'Рефлекс'],
        ['will', 'Воля'],
        ['attack', 'Броски атаки'],
        ['unarmored_defense', 'Защита без доспеха'],
        ['light_armor', 'Лёгкие доспехи'],
        ['medium_armor', 'Средние доспехи'],
        ['heavy_armor', 'Тяжёлые доспехи'],
        ['class_dc', 'Сложности классовых способностей'],
        ['spell_attack', 'Магических атак'],
        ['spell_dc', 'Сложностей заклинаний']
    ];

    for (const [code, label] of ranks) {
        choice(profile, `rank_${code}`, `Ранг владения: ${label}`, section, RANKS, 0,
            'Не обучен, обучен, эксперт, мастер или легендарный.');
    }

    for (const [code, label] of SKILLS) {
        choice(profile, `skill_${code}_rank`, `Ранг владения: ${label}`, section, RANKS, 0,
            'У Знания свой ранг для каждой области.');
    }
}

function applyPerceptionAndSaves(profile) {
    const section = SECTIONS.skills;
    const level = a('level');

    number(profile, 'perception_item_bonus', 'Восприятие: предметный бонус', section, -5, 10, 0);
    number(profile, 'perception_misc_bonus', 'Восприятие: прочие бонусы', section, -20, 20, 0);

    derived(profile, 'perception_total', 'Восприятие', section,
        op('sum', a('wisdom'), proficiencyWithUntrained(a('rank_perception'), level),
            a('perception_item_bonus'), a('perception_misc_bonus'), s('penalty_mental_rolls')),
        'Мудрость, ранг владения и предметный бонус. Без владения — «уровень минус два». ');

    derived(profile, 'perception_dc', 'Сл Восприятия', section,
        op('sum', 10, s('perception_total')),
        'Сложность для встречной проверки Восприятия.');

    for (const [code, label, ability, penalty] of [
        ['fortitude', 'Стойкость', 'constitution', 'penalty_all_rolls'],
        ['reflex', 'Рефлекс', 'dexterity', 'penalty_dexterity_rolls'],
        ['will', 'Воля', 'wisdom', 'penalty_mental_rolls']
    ]) {
        number(profile, `save_${code}_item_bonus`, `${label}: предметный бонус`, section, -5, 10, 0);
        number(profile, `save_${code}_misc_bonus`, `${label}: прочие бонусы`, section, -20, 20, 0);

        derived(profile, `save_${code}`, `Спасбросок: ${label}`, section,
            op('sum', a(ability), proficiency(a(`rank_${code}`), level),
                a(`save_${code}_item_bonus`), a(`save_${code}_misc_bonus`), s(penalty)),
            'Без владения спасбросок не получает штрафа: владение просто не добавляется.');
    }
}

function applySkills(profile) {
    const section = SECTIONS.skills;
    const level = a('level');

    for (const [code, label, ability] of SKILLS) {
        number(profile, `skill_${code}_item_bonus`, `${label}: предметный бонус`, section, -5, 10, 0);
        number(profile, `skill_${code}_misc_bonus`, `${label}: прочие бонусы`, section, -20, 20, 0);

        derived(profile, `skill_${code}`, `Навык: ${label}`, section,
            op('sum', a(ability), proficiency(a(`skill_${code}_rank`), level),
                a(`skill_${code}_item_bonus`), a(`skill_${code}_misc_bonus`), s(GROUP_PENALTY[ability])),
            'Модификатор характеристики, ранг владения, предметы и штрафы состояний.');

        derived(profile, `skill_${code}_dc`, `Сл проверки: ${label}`, section,
            op('sum', 10, proficiency(a(`skill_${code}_rank`), level)),
            'Простая сложность по уровню и рангу владения этого навыка.');
    }
}

function applyAttack(profile) {
    const section = SECTIONS.combat;
    const level = a('level');

    choice(profile, 'attack_ability', 'Характеристика выбранной атаки', section, abilityChoices(), 0,
        'Рукопашное оружие — Сила, дальний бой и фехтовальное — Ловкость, магическая атака — ментальная.');

    derived(profile, 'attack_ability_modifier', 'Модификатор характеристики атаки', section,
        choose(a('attack_ability'), abilityReferences()));

    number(profile, 'attack_weapon_item_bonus', 'Оружие: предметный бонус к атаке', section, -5, 10, 0);
    number(profile, 'attack_misc_bonus', 'Бросок атаки: прочие бонусы', section, -20, 20, 0);

    derived(profile, 'attack_proficiency', 'Владение выбранной атакой', section,
        proficiencyWithUntrained(a('rank_attack'), level),
        'Без владения оружием бросок атаки получает «уровень минус два».');

    derived(profile, 'attack_penalty', 'Групповой штраф выбранной атаки', section,
        choose(a('attack_ability'), [
            s('penalty_strength_rolls'),
            s('penalty_dexterity_rolls'),
            s('penalty_all_rolls'),
            s('penalty_mental_rolls'),
            s('penalty_mental_rolls'),
            s('penalty_mental_rolls')
        ]),
        'Состояния выбранной группы плюс общий штраф истощения и тошноты.');

    derived(profile, 'attack_total', 'Итоговый бросок атаки', section,
        op('sum', s('attack_ability_modifier'), s('attack_proficiency'),
            a('attack_weapon_item_bonus'), a('attack_misc_bonus'), s('attack_penalty')));

    choice(profile, 'damage_dice_count', 'Основные кости урона оружия', section,
        [[1, 'Одна кость'], [2, 'Две кости'], [3, 'Три кости']], 1,
        'Руническая прочность оружия увеличивает число костей урона.');

    derived(profile, 'critical_damage_dice', 'Кости урона при критическом попадании', section,
        op('multiply', 2, a('damage_dice_count')),
        'Критическое попадание удваивает число костей урона оружия.');
}

function applyDefense(profile) {
    const section = SECTIONS.defense;
    const level = a('level');

    choice(profile, 'armor_type', 'Надетый доспех', section, [
        [0, 'Без доспеха'],
        [1, 'Лёгкий'],
        [2, 'Средний'],
        [3, 'Тяжёлый']
    ], 0, 'Категория задаёт применимый ранг владения и предельный вклад Ловкости.');

    number(profile, 'armor_item_bonus_ac', 'Доспех: предметный бонус к КД', section, 0, 10, 0,
        'Значение берётся из таблицы доспеха.');
    number(profile, 'armor_dex_cap', 'Доспех: предельный вклад Ловкости', section, -5, 12, 12,
        'Значение из таблицы доспеха; большое число означает отсутствие предела.');
    number(profile, 'ac_item_bonus', 'КД: прочие предметные бонусы', section, -5, 10, 0);
    number(profile, 'ac_misc_bonus', 'КД: ситуативные бонусы и штрафы', section, -20, 20, 0);

    derived(profile, 'armor_rank', 'Ранг владения надетого доспеха', section,
        choose(a('armor_type'), [
            a('rank_unarmored_defense'),
            a('rank_light_armor'),
            a('rank_medium_armor'),
            a('rank_heavy_armor')
        ]),
        'Владение определяется категорией надетого доспеха.');

    derived(profile, 'armor_class_unarmored', 'КД без доспеха', section,
        op('sum', 10, a('dexterity'), proficiencyWithUntrained(a('rank_unarmored_defense'), level),
            a('ac_item_bonus'), a('ac_misc_bonus'), s('penalty_dexterity_rolls')),
        'Расчёт для персонажа без доспеха.');

    derived(profile, 'armor_class_armored', 'КД по надетому доспеху', section,
        op(
            'sum',
            10,
            op('min', a('dexterity'), a('armor_dex_cap')),
            a('armor_item_bonus_ac'),
            proficiencyWithUntrained(s('armor_rank'), level),
            a('ac_item_bonus'),
            a('ac_misc_bonus'),
            s('penalty_dexterity_rolls')
        ),
        'Десять, ограниченный доспехом вклад Ловкости, бонус доспеха и ранг владения им.');

    derived(profile, 'armor_class_total', 'Итоговый КД', section,
        op('sum', s('armor_class_armored'), op('multiply', -2, a('condition_flat_footed'))),
        'КД по доспеху с поправкой на состояние «застал врасплох».');

    number(profile, 'initiative_item_bonus', 'Инициатива: предметный бонус', section, -5, 10, 0);
    number(profile, 'initiative_misc_bonus', 'Инициатива: прочие бонусы', section, -20, 20, 0);

    derived(profile, 'initiative_total', 'Инициатива', section,
        op('sum', s('perception_total'), a('initiative_item_bonus'), a('initiative_misc_bonus')),
        'Бросок инициативы строится на Восприятии.');
}

function applyDamageAndHitPoints(profile) {
    number(profile, 'damage_ability_factor', 'Применение характеристики к урону: 0 или 1',
        SECTIONS.damage, 0, 1, 1,
        'Рукопашное оружие применяет модификатор характеристики, дальнее — обычно нет.');
    number(profile, 'damage_weapon_item_bonus', 'Оружие: предметный бонус к урону',
        SECTIONS.damage, -5, 10, 0);
    number(profile, 'damage_misc_bonus', 'Урон: прочие бонусы', SECTIONS.damage, -100, 100, 0);

    derived(profile, 'damage_flat_total', 'Постоянная часть урона', SECTIONS.damage,
        op('sum', op('multiply', a('damage_ability_factor'), s('attack_ability_modifier')),
            a('damage_weapon_item_bonus'), a('damage_misc_bonus'), s('attack_penalty')),
        'Штрафы состояний применяются и к броску урона.');

    const level = a('level');

    number(profile, 'ancestry_hit_points', 'Хиты происхождения', SECTIONS.resources, 0, 12, 0,
        'Прибавляются один раз; хиты класса действуют на каждом уровне.');
    choice(profile, 'class_hit_points', 'Хиты класса за уровень', SECTIONS.resources,
        [[6, 'Шесть'], [8, 'Восемь'], [10, 'Десять']], 8,
        'Кость хитов в Pathfinder 2e не бросается: значение фиксировано классом.');

    derived(profile, 'hit_points_max', 'Максимум хитов', SECTIONS.resources,
        op('sum', a('ancestry_hit_points'),
            op('multiply', level, op('sum', a('class_hit_points'), a('constitution'))),
            s('hit_points_condition_change')),
        'Хиты происхождения плюс уровень на сумму хитов класса и модификатора Телосложения.');

    derived(profile, 'dying_maximum', 'Смерть при значении «умирает»', SECTIONS.damage,
        op('sum', 4),
        'Значение фиксировано: четыре — и персонаж умирает безвозвратно.');

    derived(profile, 'dying_floor', 'Нижний предел «умирает»', SECTIONS.damage,
        op('sum', a('condition_doomed')),
        'Состояние «обречён» не позволяет снизить «умирает» ниже своего значения.');

    derived(profile, 'recover_dc', 'Сл действия «Прийти в себя»', SECTIONS.damage,
        op('sum', 15, a('condition_dying')),
        'Сложность растёт вместе со значением «умирает».');

    derived(profile, 'dying_after_wound', 'Значение «умирает» после повторного падения', SECTIONS.damage,
        op('sum', 1, a('condition_wounded')),
        'Очнувшийся персонаж снова теряет сознание со значением «умирает» один плюс «ранен».');
}

function applySpeedAndClassDC(profile) {
    const section = SECTIONS.combat;
    const level = a('level');

    number(profile, 'speed_walk_ft', 'Скорость, футов', section, 0, 100, 25,
        'Базовая скорость Pathfinder 2e — двадцать пять футов.');

    choice(profile, 'key_ability', 'Ключевая характеристика класса', section, abilityChoices(), 0,
        'Определяет сложность классовых способностей и заклинаний.');

    derived(profile, 'key_ability_modifier', 'Модификатор ключевой характеристики', section,
        choose(a('key_ability'), abilityReferences()));

    number(profile, 'power_item_bonus', 'Особенности и заклинания: предметный бонус',
        SECTIONS.powers, -5, 10, 0);

    derived(profile, 'class_dc', 'Сл классовых способностей', SECTIONS.powers,
        op('sum', 10, s('key_ability_modifier'), proficiency(a('rank_class_dc'), level)),
        'Десять, ключевая характеристика и ранг владения классовыми способностями.');

    derived(profile, 'spell_dc', 'Сл заклинаний', SECTIONS.powers,
        op('sum', 10, s('key_ability_modifier'), proficiency(a('rank_spell_dc'), level),
            a('power_item_bonus')),
        'Та же формула «десять плюс характеристика плюс владение» с предметным бонусом.');

    derived(profile, 'spell_attack_total', 'Бросок атаки заклинанием', SECTIONS.powers,
        op('sum', s('key_ability_modifier'), proficiencyWithUntrained(a('rank_spell_attack'), level),
            a('power_item_bonus'), s('penalty_mental_rolls')),
        'Магическая атака использует ментальную характеристику и её штрафы состояний.');
}

function applyResources(profile) {
    const section = SECTIONS.features;
    const daily = {daily_preparation: 'full'};

    number(profile, 'focus_pool_max', 'Очки фокуса: максимум', section, 0, 20, 0,
        'Обычно одно-три очка по классу, у монаха равно его уровню. Ноль — ресурс не предоставлен.');

    resource(profile, 'focus_points', 'Очки фокуса', section, a('focus_pool_max'), daily, 'full',
        'Восстанавливаются ежедневными приготовлениями.');

    number(profile, 'daily_feature_uses_max', 'Особенности с дневным лимитом: максимум', section, 0, 20, 0,
        'Один пул на особенности вроде быстрой алхимии или священных ударов; ноль — особенность не дана.');

    resource(profile, 'daily_feature_uses', 'Дневные применения особенностей', section,
        a('daily_feature_uses_max'), daily, 'full',
        'Событие daily_preparation соответствует ежедневным приготовлениям Pathfinder 2e.');

    resource(profile, 'hero_points', 'Очки героя', section, 1, {session_start: 1}, 0,
        'Не более одного очка; выдаются мастером на начале игры.');
}

/*
 * Экипировка Pathfinder 2e Remaster: монеты и нагрузка (Bulk).
 *
 * Предел нагрузки без штрафа равен 5 плюс модификатор Силы; при превышении
 * персонаж получает состояние «обременён» (encumbered). Это числовая часть
 * правила Bulk; сами предметы, их ранги и владение разбираются модулями
 * каталога и книги правил, а не пресетом.
 */
function applyEquipment(profile) {
    const section = SECTIONS.equipment;

    const coins = [
        ['copper', 'Медные монеты'],
        ['silver', 'Серебряные монеты'],
        ['gold', 'Золотые монеты'],
        ['platinum', 'Платиновые монеты']
    ];

    for (const [code, label] of coins) {
        number(profile, `coins_${code}`, label, section, 0, 1000000);
    }

    /*
     * Обмен Pathfinder 2e: 1 зм = 10 см = 100 мм; 1 пм = 10 зм.
     * Свод в золото округляется вниз: дробные единицы обмена не хранятся.
     */
    const money = op(
        'sum',
        a('coins_gold'),
        op('floor_div', a('coins_silver'), 10),
        op('floor_div', a('coins_copper'), 100),
        op('multiply', a('coins_platinum'), 10)
    );

    derived(profile, 'money_gold_total', 'Деньги в золотых монетах', section, money);

    number(profile, 'bulk_carried', 'Несомая нагрузка, единицы Bulk', section, 0, 1000, 0,
        'Ручной снимок переносимого; предметы и их Bulk разбираются модулями каталога.');

    derived(profile, 'bulk_limit', 'Предел нагрузки без штрафа', section,
        op('sum', 5, a('strength')),
        '5 плюс модификатор Силы; при превышении персонаж обременён.');

    derived(profile, 'bulk_excess', 'Избыток нагрузки сверх предела', section,
        op('max', 0, op('subtract', a('bulk_carried'), s('bulk_limit'))),
        'Ноль — нагрузка в пределах; больше нуля — состояние «обременён».');
}

export function createPathfinder2eRemasterNumericProfile() {
    const profile = {
        schema_version: 4,
        calculations: {attributes: {}, derived: {}},
        initial_attributes: {},
        resources: {}
    };

    applyAbilities(profile);
    applyConditions(profile);
    applyRanks(profile);
    applyPerceptionAndSaves(profile);
    applySkills(profile);
    applyAttack(profile);
    applyDefense(profile);
    applyDamageAndHitPoints(profile);
    applySpeedAndClassDC(profile);
    applyResources(profile);
    applyEquipment(profile);
    applyPathfinderRemasterRulebook(profile);

    return profile;
}
