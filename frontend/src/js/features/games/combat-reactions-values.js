// frontend/src/js/features/games/combat-reactions-values.js

/**
 * Разбор и проверка окон реакций боя (ТЗ §6.4, ПР-17).
 *
 * Ручная подача оставляет окно в ожидании и приостанавливает продвижение
 * очереди; автоматическая подача закрывается готовым решением сразу.
 */

export const REACTION_STATUS_LABELS = Object.freeze({
    pending: 'ожидает решения',
    resolved: 'принято',
    declined: 'отклонено',
    cancelled: 'отменено'
});

export const REACTION_MODE_LABELS = Object.freeze({
    manual: 'ручная подача',
    automatic: 'автоматическая'
});

export const REACTION_STATUSES = Object.freeze(Object.keys(REACTION_STATUS_LABELS));
export const REACTION_MODES = Object.freeze(Object.keys(REACTION_MODE_LABELS));

export const MAX_REACTOR_LENGTH = 100;
export const MAX_TRIGGER_LENGTH = 200;
export const MAX_DECISION_LENGTH = 500;

function text(value) {
    return typeof value === 'string' ? value.trim() : '';
}

export function validateReactionWindow(data, sessionId) {
    if (!data || typeof data !== 'object' || Array.isArray(data)) {
        throw new Error('Сервер вернул неподдерживаемое окно реакции.');
    }

    if (typeof data.id !== 'string' || !data.id || data.session_id !== sessionId) {
        throw new Error('Сервер вернул окно реакции другой сессии.');
    }

    if (!REACTION_MODES.includes(data.mode)) {
        throw new Error('Сервер вернул неизвестный режим окна реакции.');
    }

    if (!REACTION_STATUSES.includes(data.status)) {
        throw new Error('Сервер вернул неизвестное состояние окна реакции.');
    }

    if (typeof data.reactor !== 'string' || !data.reactor.trim()) {
        throw new Error('Сервер вернул окно реакции без участника.');
    }

    if (typeof data.trigger !== 'string' || !data.trigger.trim()) {
        throw new Error('Сервер вернул окно реакции без повода.');
    }

    if (data.decision !== null && data.decision !== undefined && typeof data.decision !== 'string') {
        throw new Error('Сервер вернул некорректное решение окна реакции.');
    }

    return {
        id: data.id,
        reactor: data.reactor.trim(),
        trigger: data.trigger.trim(),
        mode: data.mode,
        status: data.status,
        decision: typeof data.decision === 'string' ? data.decision : null,
        createdAt: typeof data.created_at === 'string' ? data.created_at : null,
        decidedAt: typeof data.decided_at === 'string' ? data.decided_at : null
    };
}

export function validateReactionList(data, sessionId) {
    if (!Array.isArray(data)) {
        throw new Error('Сервер вернул неподдерживаемый список окон реакций.');
    }

    return data.map((item) => validateReactionWindow(item, sessionId));
}

export function buildReactionPayload({ reactor, trigger, mode, decision }) {
    const preparedReactor = text(reactor);
    const preparedTrigger = text(trigger);
    const preparedMode = mode === 'automatic' ? 'automatic' : 'manual';

    if (!preparedReactor) {
        throw new Error('Выберите участника реакции.');
    }

    if (preparedReactor.length > MAX_REACTOR_LENGTH) {
        throw new Error(`Имя участника реакции не длиннее ${MAX_REACTOR_LENGTH} символов.`);
    }

    if (!preparedTrigger) {
        throw new Error('Укажите повод реакции.');
    }

    if (preparedTrigger.length > MAX_TRIGGER_LENGTH) {
        throw new Error(`Повод реакции не длиннее ${MAX_TRIGGER_LENGTH} символов.`);
    }

    if (preparedMode === 'automatic') {
        const preparedDecision = text(decision);

        if (!preparedDecision) {
            throw new Error('Автоматическая подача обязана нести готовое решение.');
        }

        if (preparedDecision.length > MAX_DECISION_LENGTH) {
            throw new Error(`Решение реакции не длиннее ${MAX_DECISION_LENGTH} символов.`);
        }

        return {
            reactor: preparedReactor,
            trigger: preparedTrigger,
            mode: preparedMode,
            decision: preparedDecision
        };
    }

    if (text(decision)) {
        throw new Error('Ручная подача не может содержать решение до ответа мастера.');
    }

    return { reactor: preparedReactor, trigger: preparedTrigger, mode: preparedMode };
}

export function buildDecisionPayload({ accepted, decision }) {
    const preparedDecision = text(decision);

    if (typeof accepted !== 'boolean') {
        throw new Error('Решение по окну реакции должно быть принято или отклонено.');
    }

    if (preparedDecision.length > MAX_DECISION_LENGTH) {
        throw new Error(`Решение реакции не длиннее ${MAX_DECISION_LENGTH} символов.`);
    }

    return { accepted, decision: preparedDecision || null };
}

export function describeReaction(window) {
    const mode = REACTION_MODE_LABELS[window.mode] ?? window.mode;
    const status = REACTION_STATUS_LABELS[window.status] ?? window.status;
    const decision = window.decision ? ` Решение: ${window.decision}.` : '';

    return `${window.reactor} — ${window.trigger} (${mode}): ${status}.${decision}`;
}
