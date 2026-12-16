// frontend/src/js/features/games/combat-outcomes-values.js

/**
 * Исходы стороны, завершающие бой по правилам (ТЗ §6.4, ПР-17).
 *
 * Нейтрализация, сдача или побег стороны — повод завершить бой. Исход
 * заявляет сторона (имя участника или группа очереди), применяет его
 * мастер: подтверждение завершает бой, отказ оставляет бой идущим.
 */

export const COMBAT_OUTCOME_LABELS = Object.freeze({
    neutralized: 'нейтрализация стороны',
    surrender: 'сдача стороны',
    fled: 'побег стороны'
});

export const COMBAT_OUTCOME_STATUS_LABELS = Object.freeze({
    pending: 'ждёт подтверждения мастера',
    applied: 'бой завершён по правилам',
    declined: 'отклонено мастером',
    cancelled: 'отменено'
});

export const COMBAT_OUTCOME_CODES = Object.freeze(Object.keys(COMBAT_OUTCOME_LABELS));
export const COMBAT_OUTCOME_STATUSES = Object.freeze(Object.keys(COMBAT_OUTCOME_STATUS_LABELS));

export const MAX_OUTCOME_SIDE_LENGTH = 100;
export const MAX_OUTCOME_NOTE_LENGTH = 500;

function text(value) {
    return typeof value === 'string' ? value.trim() : '';
}

export function parseCombatOutcomeCode(value) {
    const raw = text(value);

    if (!COMBAT_OUTCOME_CODES.includes(raw)) {
        throw new Error('Исход стороны выбирается из списка: нейтрализация, сдача или побег стороны.');
    }

    return raw;
}

export function parseCombatOutcomeSideKey(value) {
    const raw = text(value);

    if (!raw) {
        throw new Error('Сторона исхода — имя участника или группа очереди ходов.');
    }

    if (raw.length > MAX_OUTCOME_SIDE_LENGTH) {
        throw new Error(`Сторона исхода не длиннее ${MAX_OUTCOME_SIDE_LENGTH} символов.`);
    }

    return raw;
}

export function readCombatOutcomeCode(form) {
    const field = form.elements.namedItem('outcome_code');

    return parseCombatOutcomeCode(field && typeof field.value === 'string' ? field.value : '');
}

export function readCombatOutcomeSideKey(form) {
    const field = form.elements.namedItem('side_key');

    return parseCombatOutcomeSideKey(field && typeof field.value === 'string' ? field.value : '');
}

export function readCombatOutcomeNote(form) {
    const field = form.elements.namedItem('note');

    return field && typeof field.value === 'string' ? field.value : '';
}

export function validateCombatOutcome(data, sessionId) {
    if (!data || typeof data !== 'object' || Array.isArray(data)) {
        throw new Error('Сервер вернул неподдерживаемый исход стороны.');
    }

    if (typeof data.id !== 'string' || !data.id || data.session_id !== sessionId) {
        throw new Error('Сервер вернул исход стороны другой сессии.');
    }

    if (!COMBAT_OUTCOME_CODES.includes(data.outcome_code)) {
        throw new Error('Сервер вернул неизвестный исход стороны.');
    }

    if (!COMBAT_OUTCOME_STATUSES.includes(data.status)) {
        throw new Error('Сервер вернул неизвестное состояние исхода стороны.');
    }

    if (typeof data.side_key !== 'string' || !data.side_key.trim()) {
        throw new Error('Сервер вернул некорректную сторону исхода.');
    }

    if (data.note !== null && data.note !== undefined && typeof data.note !== 'string') {
        throw new Error('Сервер вернул некорректное пояснение исхода стороны.');
    }

    return {
        id: data.id,
        sideKey: data.side_key,
        outcomeCode: data.outcome_code,
        note: typeof data.note === 'string' ? data.note : null,
        status: data.status,
        createdBy: typeof data.created_by === 'string' ? data.created_by : null,
        decidedAt: typeof data.decided_at === 'string' ? data.decided_at : null
    };
}

export function validateCombatOutcomeList(data, sessionId) {
    if (!Array.isArray(data)) {
        throw new Error('Сервер вернул неподдерживаемый список исходов стороны.');
    }

    return data.map((item) => validateCombatOutcome(item, sessionId));
}

export function buildCombatOutcomePayload({ sideKey, outcomeCode, note }) {
    const preparedSide = parseCombatOutcomeSideKey(sideKey);
    const code = parseCombatOutcomeCode(outcomeCode);
    const preparedNote = text(note);

    if (preparedNote.length > MAX_OUTCOME_NOTE_LENGTH) {
        throw new Error(`Пояснение исхода не длиннее ${MAX_OUTCOME_NOTE_LENGTH} символов.`);
    }

    const payload = { side_key: preparedSide, outcome_code: code };

    if (preparedNote) {
        payload.note = preparedNote;
    }

    return payload;
}

export function buildCombatOutcomeDecision({ accepted }) {
    if (typeof accepted !== 'boolean') {
        throw new Error('Решение по исходу стороны должно быть принято или отклонено.');
    }

    return { accepted };
}

export function describeCombatOutcome(outcome) {
    const label = COMBAT_OUTCOME_LABELS[outcome.outcomeCode] ?? outcome.outcomeCode;
    const status = COMBAT_OUTCOME_STATUS_LABELS[outcome.status] ?? outcome.status;
    const note = outcome.note ? ` — ${outcome.note}` : '';

    return `${outcome.sideKey}: ${label}${note}. ${status}.`;
}
