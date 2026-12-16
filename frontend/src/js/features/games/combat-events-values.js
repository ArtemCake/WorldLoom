// frontend/src/js/features/games/combat-events-values.js

/**
 * События правил, запускающие бой (ТЗ §6.4, ПР-17).
 *
 * Событие (нападение, обнаружение после провала скрытности) фиксирует
 * причину и ждёт подтверждения мастера: состав подтверждает мастер,
 * подтверждение запускает очередь ходов.
 */

export const COMBAT_EVENT_LABELS = Object.freeze({
    attack: 'нападение',
    stealth_failed: 'обнаружение после провала скрытности'
});

export const COMBAT_EVENT_STATUS_LABELS = Object.freeze({
    pending: 'ждёт подтверждения мастера',
    started: 'бой начат',
    declined: 'отклонено мастером',
    cancelled: 'отменено'
});

export const COMBAT_EVENT_CODES = Object.freeze(Object.keys(COMBAT_EVENT_LABELS));
export const COMBAT_EVENT_STATUSES = Object.freeze(Object.keys(COMBAT_EVENT_STATUS_LABELS));

export const MAX_EVENT_NOTE_LENGTH = 500;

function text(value) {
    return typeof value === 'string' ? value.trim() : '';
}

export function parseCombatEventCode(value) {
    const raw = text(value);

    if (!COMBAT_EVENT_CODES.includes(raw)) {
        throw new Error('Событие правил выбирается из списка: нападение или обнаружение после провала скрытности.');
    }

    return raw;
}

export function readCombatEventCode(form) {
    const field = form.elements.namedItem('event_code');

    return parseCombatEventCode(field && typeof field.value === 'string' ? field.value : '');
}

export function readCombatEventNote(form) {
    const field = form.elements.namedItem('note');

    return field && typeof field.value === 'string' ? field.value : '';
}

export function validateCombatEvent(data, sessionId) {
    if (!data || typeof data !== 'object' || Array.isArray(data)) {
        throw new Error('Сервер вернул неподдерживаемое событие правил.');
    }

    if (typeof data.id !== 'string' || !data.id || data.session_id !== sessionId) {
        throw new Error('Сервер вернул событие правил другой сессии.');
    }

    if (!COMBAT_EVENT_CODES.includes(data.event_code)) {
        throw new Error('Сервер вернул неизвестное событие правил.');
    }

    if (!COMBAT_EVENT_STATUSES.includes(data.status)) {
        throw new Error('Сервер вернул неизвестное состояние события правил.');
    }

    if (data.note !== null && data.note !== undefined && typeof data.note !== 'string') {
        throw new Error('Сервер вернул некорректное пояснение события правил.');
    }

    if (data.proposed_order !== null && data.proposed_order !== undefined && !Array.isArray(data.proposed_order)) {
        throw new Error('Сервер вернул некорректный предложенный состав боя.');
    }

    return {
        id: data.id,
        eventCode: data.event_code,
        note: typeof data.note === 'string' ? data.note : null,
        proposedOrder: Array.isArray(data.proposed_order) ? data.proposed_order : null,
        status: data.status,
        createdBy: typeof data.created_by === 'string' ? data.created_by : null,
        decidedAt: typeof data.decided_at === 'string' ? data.decided_at : null
    };
}

export function validateCombatEventList(data, sessionId) {
    if (!Array.isArray(data)) {
        throw new Error('Сервер вернул неподдерживаемый список событий правил.');
    }

    return data.map((item) => validateCombatEvent(item, sessionId));
}

export function buildCombatEventPayload({ eventCode, note, combatants = null }) {
    const code = parseCombatEventCode(eventCode);
    const preparedNote = text(note);

    if (preparedNote.length > MAX_EVENT_NOTE_LENGTH) {
        throw new Error(`Пояснение события не длиннее ${MAX_EVENT_NOTE_LENGTH} символов.`);
    }

    const payload = { event_code: code };

    if (preparedNote) {
        payload.note = preparedNote;
    }

    if (Array.isArray(combatants) && combatants.length) {
        payload.proposed_order = combatants;
    }

    return payload;
}

export function buildCombatEventDecision({ accepted, combatants = null }) {
    if (typeof accepted !== 'boolean') {
        throw new Error('Решение по событию правил должно быть принято или отклонено.');
    }

    const payload = { accepted };

    if (accepted && Array.isArray(combatants) && combatants.length) {
        payload.combatants = combatants;
    }

    return payload;
}

export function describeCombatEvent(event) {
    const label = COMBAT_EVENT_LABELS[event.eventCode] ?? event.eventCode;
    const status = COMBAT_EVENT_STATUS_LABELS[event.status] ?? event.status;
    const note = event.note ? ` — ${event.note}` : '';

    return `${label}${note}: ${status}.`;
}
