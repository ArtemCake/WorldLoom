// frontend/src/js/features/game-systems/editor/presets/preset-dsl.js

/*
 * Построители числовых профилей пресетов.

 * Здесь нет правил конкретной игровой системы.
 * Модуль описывает только способ записи полей, формул и ресурсов
 * в формате, который принимают схема бэкенда и редактор.
 */

function op(operation, ...args) {
    return {operation, arguments: args};
}

function a(code) {
    return `attribute.${code}`;
}

function s(code) {
    return `stat.${code}`;
}

function reserve(profile, kind, code) {
    if (Object.hasOwn(profile.calculations[kind], code)) {
        throw new Error(`Повторное определение параметра пресета: ${kind}.${code}`);
    }
}

function number(profile, code, label, section, minimum, maximum, initial = 0, description = '') {
    reserve(profile, 'attributes', code);

    profile.calculations.attributes[code] = {
        label,
        section,
        description,
        min_value: minimum,
        max_value: maximum
    };

    profile.initial_attributes[code] = initial;
}

function choice(profile, code, label, section, options, initial = 0, description = '') {
    reserve(profile, 'attributes', code);

    const choices = options.map(([value, title]) => ({value, label: title}));
    const values = choices.map((item) => item.value);

    profile.calculations.attributes[code] = {
        label,
        section,
        description,
        field_type: 'choice',
        choices,
        min_value: Math.min(...values),
        max_value: Math.max(...values)
    };

    profile.initial_attributes[code] = initial;
}

function derived(profile, code, label, section, formula, description = '') {
    reserve(profile, 'derived', code);

    profile.calculations.derived[code] = {label, section, formula, description};
}

function flag(profile, code, label, section, description = '') {
    choice(profile, code, label, section, [[0, 'Нет'], [1, 'Да']], 0, description);
}

function resource(profile, code, label, section, maximum, recovery = {}, initial = 'full', description = '') {
    if (Object.hasOwn(profile.resources, code)) {
        throw new Error(`Повторное определение ресурса пресета: ${code}`);
    }

    profile.resources[code] = {label, section, maximum, initial, recovery, description};
}

// Индикатор value >= threshold для целого неотрицательного значения.
function atLeast(value, threshold) {
    return op('min', 1, op('max', 0, op('sum', value, 1 - threshold)));
}

// Индикатор выбора конкретного целого значения.
function equals(value, expected) {
    return op('subtract', atLeast(value, expected), atLeast(value, expected + 1));
}

/*
 * Значение по строке таблицы.
 * rows[0] соответствует нулевому значению, rows[n] — значению n.
 */
function lookup(value, rows) {
    const terms = [rows[0]];

    for (let index = 1; index < rows.length; index += 1) {
        const difference = rows[index] - rows[index - 1];

        if (difference !== 0) {
            terms.push(op('multiply', difference, atLeast(value, index)));
        }
    }

    // Не превышаем ограничение количества аргументов операции.
    while (terms.length > 16) {
        terms.splice(0, 16, op('sum', ...terms.slice(0, 16)));
    }

    return op('sum', ...terms);
}

// Альтернативы выбираются по индексу; индекс 0 — первая альтернатива.
function choose(value, alternatives) {
    const terms = alternatives.map((formula, index) => op('multiply', equals(value, index), formula));

    return op('sum', ...terms);
}

export {op, a, s, number, choice, derived, flag, resource, atLeast, equals, lookup, choose};
