// frontend/src/js/features/games/combat-values.js

const DB_INT_MAX = 2147483647;

// Длительность раунда: срок задают правила игры, предел — сутки.
export const MAX_ROUND_SECONDS = 86400;

// Порядок ходов (ТЗ §6.4): мастер перечисляет его сам или сервер
// рассчитывает по инициативе участников.
export const ORDER_SORTS = ['manual', 'initiative'];

export function parseOrderSort(value) {
    const raw = String(value ?? '').trim();

    if (!ORDER_SORTS.includes(raw)) {
        throw new Error('Порядок ходов выбирается из списка: ручной или по инициативе.');
    }

    return raw;
}

export function readOrderSort(form) {
    const field = form.elements.namedItem('order_sort');

    return parseOrderSort(field && typeof field.value === 'string' ? field.value : 'manual');
}

// Бросок инициативы по правилам системы (ТЗ §6.4): кубики бросает сервер,
// а модификатор — ссылка показателя закреплённой публикации, а не число.
// Грамматика совпадает с исполнителем проверок (attribute/stat + код).
export const INITIATIVE_MODIFIER_PATTERN = /^(attribute|stat)\.[a-z][a-z0-9_]{0,39}$/;

export function parseInitiativeModifier(value) {
    const raw = String(value ?? '').trim();

    if (!raw) {
        return null;
    }

    if (!INITIATIVE_MODIFIER_PATTERN.test(raw)) {
        throw new Error('Модификатор инициативы — ссылка показателя профиля вида attribute.код или stat.код, либо оставьте поле пустым.');
    }

    return raw;
}

// Флаги формы читаются без DOM-классов: так проверка работает и в Node-тестах.
export function readInitiativeRoll(form) {
    const field = form.elements.namedItem('roll_initiative');
    const roll = Boolean(field && field.checked);

    if (!roll) {
        return { roll: false, modifier: null };
    }

    const modifierField = form.elements.namedItem('initiative_modifier');

    return { roll: true, modifier: parseInitiativeModifier(modifierField ? modifierField.value : '') };
}

export function parseRoundDuration(value) {
    if (value === null || value === undefined) {
        return null;
    }

    const raw = String(value).trim();

    if (!raw) {
        return null;
    }

    const seconds = Number(raw);

    if (!Number.isInteger(seconds) || seconds < 1 || seconds > MAX_ROUND_SECONDS) {
        throw new Error(`Длительность раунда задаётся целым числом от 1 до ${MAX_ROUND_SECONDS} секунд или остаётся пустой.`);
    }

    return seconds;
}

export function readRoundDuration(form) {
    const field = form.elements.namedItem('round_duration_seconds');

    if (!(field instanceof HTMLInputElement)) {
        return null;
    }

    return parseRoundDuration(field.value);
}

export function readCombatants(form) {
    const field = form.elements.namedItem('combatants');

    if (!(field instanceof HTMLTextAreaElement)) {
        throw new Error('Не найдено поле участников боя.');
    }

    const lines = field.value.split(/\r?\n/).map((line) => line.trim()).filter(Boolean);

    if (!lines.length || lines.length > 1000) {
        throw new Error('Укажите от 1 до 1000 участников: каждый на отдельной строке.');
    }

    return lines.map((line, index) => {
        const separator = line.lastIndexOf(';');
        const name = (separator < 0 ? line : line.slice(0, separator)).trim();
        const rawInitiative = separator < 0 ? '' : line.slice(separator + 1).trim();
        const initiative = rawInitiative === '' ? null : Number(rawInitiative);

        if (!name) {
            throw new Error(`В строке ${index + 1} не указано имя участника.`);
        }

        if (initiative !== null && !Number.isFinite(initiative)) {
            throw new Error(`В строке ${index + 1} инициатива должна быть числом или оставаться пустой.`);
        }

        return { name, initiative };
    });
}

export function validateCombatState(data, sessionId) {
    if (!data || data.session_id !== sessionId || typeof data.session_active !== 'boolean'
        || typeof data.combat_active !== 'boolean' || !Array.isArray(data.turn_order)) {
        throw new Error('Сервер вернул неподдерживаемое состояние боя.');
    }

    const order = data.turn_order;

    for (const entry of order) {
        if (!entry || typeof entry !== 'object' || Array.isArray(entry)
            || (entry.name !== null && typeof entry.name !== 'string')
            || (entry.initiative !== null && (typeof entry.initiative !== 'number' || !Number.isFinite(entry.initiative)))) {
            throw new Error('Сервер вернул некорректную запись участника боя.');
        }
    }

    const duration = data.round_duration_seconds ?? null;

    if (duration !== null && (!Number.isInteger(duration) || duration < 1 || duration > MAX_ROUND_SECONDS)) {
        throw new Error('Сервер вернул некорректную длительность раунда.');
    }

    const hasTracker = data.round_number !== null;

    if (!hasTracker) {
        if (data.combat_active || order.length || data.current_index !== null) {
            throw new Error('Сервер вернул противоречивое состояние отсутствующей очереди.');
        }
    } else {
        if (!Number.isInteger(data.round_number) || data.round_number < 1 || data.round_number > DB_INT_MAX) {
            throw new Error('Сервер вернул некорректный номер раунда.');
        }

        if (order.length === 0 ? data.current_index !== null
            : !Number.isInteger(data.current_index) || data.current_index < 0 || data.current_index >= order.length) {
            throw new Error('Сервер вернул некорректное положение текущего хода.');
        }
    }

    return { ...data, round_duration_seconds: duration, hasTracker };
}
