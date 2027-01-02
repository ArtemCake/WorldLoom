// frontend/src/js/features/characters/sheet-values.js

// Чистая логика редактора игрового листа: разбор состояний (conditions),
// проверка числовых полей и сборка тел запросов к прежним боевым полям,
// ячейкам заклинаний, инвентарю. Без DOM и сети — тестируется в node:test.

export const CONDITION_SEPARATOR = ',';
export const DEATH_SAVE_LIMIT = 3;
export const SHEET_INTEGER_LIMIT = 2147483647;

/** Целое число из строки поля ввода либо null, если поле пусто. */
export function parseOptionalInt(raw, label) {
    const text = typeof raw === 'number' ? String(raw) : String(raw ?? '').trim();

    if (text === '') return null;
    if (!/^-?\d+$/.test(text)) {
        throw new Error(`${label}: требуется целое число.`);
    }

    const value = Number(text);

    if (!Number.isSafeInteger(value) || Math.abs(value) > SHEET_INTEGER_LIMIT) {
        throw new Error(`${label}: число вне допустимого диапазона.`);
    }

    return value;
}

/** Обязательное неотрицательное целое (хиты, количество, заряды). */
export function parseNonNegativeInt(raw, label) {
    const value = parseOptionalInt(raw, label);

    if (value === null) {
        throw new Error(`${label}: укажите значение.`);
    }

    if (value < 0) {
        throw new Error(`${label}: значение не может быть отрицательным.`);
    }

    return value;
}

/** Счётчик спасбросков от смерти: целое от 0 до трёх. */
export function parseDeathSave(raw, label) {
    const value = parseOptionalInt(raw, label);

    if (value === null) return null;
    if (value < 0 || value > DEATH_SAVE_LIMIT) {
        throw new Error(`${label}: допустимо от 0 до ${DEATH_SAVE_LIMIT}.`);
    }

    return value;
}

/** Разобрать строку или список состояний в список без пустых элементов. */
export function parseConditionList(raw) {
    const source = Array.isArray(raw) ? raw : String(raw ?? '').split(CONDITION_SEPARATOR);

    return source
        .map((item) => String(item ?? '').trim())
        .filter(Boolean);
}

/** Состояния листа в одну строку для поля ввода (только список строк). */
export function formatConditions(conditions) {
    if (!Array.isArray(conditions)) return '';

    return conditions.join(`${CONDITION_SEPARATOR} `);
}

/**
 * Собрать тело PATCH прежних боевых полей листа.
 *
 * В тело попадают только заполненные поля; состояния передаются списком.
 * ``values``: { hpCurrent, hpTemp, deathSuccess, deathFailure, conditionsText }.
 */
export function buildLegacyUpdate(expectedRevision, values) {
    const body = { expected_revision: expectedRevision };

    const hpCurrent = parseOptionalInt(values?.hpCurrent, 'Текущие хиты');
    const hpTemp = parseOptionalInt(values?.hpTemp, 'Временные хиты');
    const deathSuccess = parseDeathSave(values?.deathSuccess, 'Успешные спасброски');
    const deathFailure = parseDeathSave(values?.deathFailure, 'Провальные спасброски');

    if (hpCurrent !== null) {
        if (hpCurrent < 0) throw new Error('Текущие хиты: значение не может быть отрицательным.');
        body.hp_current = hpCurrent;
    }

    if (hpTemp !== null) {
        if (hpTemp < 0) throw new Error('Временные хиты: значение не может быть отрицательным.');
        body.hp_temp = hpTemp;
    }

    if (deathSuccess !== null) body.death_save_successes = deathSuccess;
    if (deathFailure !== null) body.death_save_failures = deathFailure;

    // Состояния передаём всегда: пустая строка очищает список.
    body.conditions = parseConditionList(values?.conditionsText);

    return body;
}

/**
 * Собрать тело PATCH ячеек заклинаний.
 *
 * ``slots``: { level: { slotLevel: count } }. Пустые уровни отбрасываются.
 */
export function buildSpellSlotsPayload(expectedRevision, slots) {
    const normalized = {};

    for (const [level, bySlot] of Object.entries(slots ?? {})) {
        const slotCounts = {};

        for (const [slotLevel, rawCount] of Object.entries(bySlot ?? {})) {
            const count = parseOptionalInt(rawCount, `Ячейка ${level}/${slotLevel}`);

            if (count !== null && count >= 0) slotCounts[String(slotLevel)] = count;
        }

        if (Object.keys(slotCounts).length) normalized[String(level)] = slotCounts;
    }

    return { expected_revision: expectedRevision, slots: normalized };
}

/** Тело POST нового предмета в инвентарь. */
export function buildInventoryAddPayload(itemId, quantity, customName) {
    if (!itemId) throw new Error('Выберите предмет из справочника.');

    const rawQuantity = quantity == null || String(quantity).trim() === '' ? 1 : quantity;
    const count = parseNonNegativeInt(rawQuantity, 'Количество');

    if (count < 1) throw new Error('Количество: не менее одного предмета.');

    const payload = { item_id: itemId, quantity: count };
    const name = typeof customName === 'string' ? customName.trim() : '';

    if (name) payload.custom_name = name;

    return payload;
}

/**
 * Собрать тело PATCH предмета инвентаря.
 *
 * В тело попадают только определённые поля; флаги передаются как есть.
 */
export function buildInventoryUpdatePayload(values) {
    const body = {};

    const quantity = parseOptionalInt(values?.quantity, 'Количество');

    if (quantity !== null) {
        if (quantity < 1) throw new Error('Количество: не менее одного предмета.');
        body.quantity = quantity;
    }

    if (typeof values?.isAttuned === 'boolean') body.is_attuned = values.isAttuned;
    if (typeof values?.isEquipped === 'boolean') body.is_equipped = values.isEquipped;

    const slot = typeof values?.equippedSlot === 'string' ? values.equippedSlot.trim() : '';

    if (slot) {
        if ([...slot].length > 30) throw new Error('Слот экипировки: не более 30 символов.');
        body.equipped_slot = slot;
    }

    const ammo = parseOptionalInt(values?.ammoCount, 'Боеприпасы');

    if (ammo !== null) body.ammo_count = ammo;

    const charges = parseOptionalInt(values?.chargesCurrent, 'Заряды');

    if (charges !== null) body.charges_current = charges;

    const name = typeof values?.customName === 'string' ? values.customName.trim() : '';

    if (name) {
        if ([...name].length > 255) throw new Error('Название: не более 255 символов.');
        body.custom_name = name;
    }

    return body;
}