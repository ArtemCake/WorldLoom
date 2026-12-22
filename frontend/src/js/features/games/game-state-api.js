// frontend/src/js/features/games/game-state-api.js

import { GameRequestError, requestGameJson } from './game-http.js';

export { GameRequestError as GameStateApiError };

function encodeId(value) {
    if (typeof value !== 'string' || !value.trim()) {
        throw new GameRequestError('Не указан идентификатор объекта.');
    }

    return encodeURIComponent(value.trim());
}

function sessionPath(sessionId, suffix) {
    return `/sessions/${encodeId(sessionId)}/${suffix}`;
}

export const gameStateApi = Object.freeze({
    listTokens(sessionId) {
        return requestGameJson(sessionPath(sessionId, 'tokens'));
    },

    createToken(payload) {
        return requestGameJson('/sessions/tokens', { method: 'POST', body: payload });
    },

    updateToken(tokenId, payload) {
        return requestGameJson(`/sessions/tokens/${encodeId(tokenId)}`, { method: 'PATCH', body: payload });
    },

    moveToken(tokenId, payload) {
        return requestGameJson(`/sessions/tokens/${encodeId(tokenId)}/move`, { method: 'POST', body: payload });
    },

    deleteToken(tokenId) {
        return requestGameJson(`/sessions/tokens/${encodeId(tokenId)}`, { method: 'DELETE' });
    },

    getCombatState(sessionId) {
        return requestGameJson(sessionPath(sessionId, 'combat'));
    },

    startCombat(sessionId, combatants, { roundDurationSeconds = null, orderMode = null, orderSort = null, rollInitiative = false, initiativeModifier = null } = {}) {
        if (!Array.isArray(combatants)) {
            throw new GameRequestError('Участники боя должны передаваться списком.');
        }

        const query = new URLSearchParams();

        if (orderMode !== null) {
            query.set('order_mode', orderMode);
        }

        if (orderSort !== null) {
            if (orderSort !== 'manual' && orderSort !== 'initiative') {
                throw new GameRequestError('Порядок ходов выбирается из списка: ручной или по инициативе.');
            }

            query.set('order_sort', orderSort);
        }

        // Бросок инициативы по правилам системы (ТЗ §6.4): только при расчётном порядке.
        if (rollInitiative) {
            if (orderSort !== 'initiative') {
                throw new GameRequestError('Бросок инициативы возможен только при расчётном порядке ходов.');
            }

            query.set('roll_initiative', 'true');

            if (initiativeModifier !== null) {
                if (typeof initiativeModifier !== 'string' || !initiativeModifier.trim()) {
                    throw new GameRequestError('Модификатор инициативы задаётся ссылкой показателя профиля или остаётся пустым.');
                }

                query.set('initiative_modifier', initiativeModifier.trim());
            }
        }

        if (roundDurationSeconds !== null) {
            if (!Number.isInteger(roundDurationSeconds) || roundDurationSeconds < 1 || roundDurationSeconds > 86400) {
                throw new GameRequestError('Длительность раунда задаётся целым числом от 1 до 86400 секунд.');
            }

            query.set('round_duration_seconds', String(roundDurationSeconds));
        }

        const suffix = query.size ? `?${query.toString()}` : '';
        return requestGameJson(sessionPath(sessionId, `combat${suffix}`), { method: 'POST', body: { entries: combatants } });
    },

    setRoundDuration(sessionId, seconds) {
        if (!Number.isInteger(seconds) || seconds < 1 || seconds > 86400) {
            throw new GameRequestError('Длительность раунда задаётся целым числом от 1 до 86400 секунд.');
        }

        return requestGameJson(sessionPath(sessionId, 'combat/round-duration'), { method: 'PATCH', body: { seconds } });
    },

    nextTurn(sessionId) {
        return requestGameJson(sessionPath(sessionId, 'combat/next-turn'), { method: 'POST' });
    },

    endCombat(sessionId) {
        return requestGameJson(sessionPath(sessionId, 'combat/end'), { method: 'POST' });
    },

    listCombatEvents(sessionId, status = null) {
        const query = new URLSearchParams();

        if (status !== null) {
            query.set('status', status);
        }

        const suffix = query.size ? `?${query.toString()}` : '';
        return requestGameJson(sessionPath(sessionId, `combat/events${suffix}`));
    },

    createCombatEvent(sessionId, payload) {
        return requestGameJson(sessionPath(sessionId, 'combat/events'), { method: 'POST', body: payload });
    },

    decideCombatEvent(sessionId, eventId, payload) {
        return requestGameJson(
            sessionPath(sessionId, `combat/events/${encodeId(eventId)}/decision`),
            { method: 'POST', body: payload }
        );
    },

    cancelCombatEvent(sessionId, eventId) {
        return requestGameJson(sessionPath(sessionId, `combat/events/${encodeId(eventId)}/cancel`), { method: 'POST' });
    },

    listCombatOutcomes(sessionId, status = null) {
        const query = new URLSearchParams();

        if (status !== null) {
            query.set('status', status);
        }

        const suffix = query.size ? `?${query.toString()}` : '';
        return requestGameJson(sessionPath(sessionId, `combat/outcomes${suffix}`));
    },

    createCombatOutcome(sessionId, payload) {
        return requestGameJson(sessionPath(sessionId, 'combat/outcomes'), { method: 'POST', body: payload });
    },

    decideCombatOutcome(sessionId, outcomeId, payload) {
        return requestGameJson(
            sessionPath(sessionId, `combat/outcomes/${encodeId(outcomeId)}/decision`),
            { method: 'POST', body: payload }
        );
    },

    cancelCombatOutcome(sessionId, outcomeId) {
        return requestGameJson(sessionPath(sessionId, `combat/outcomes/${encodeId(outcomeId)}/cancel`), { method: 'POST' });
    },

    listReactions(sessionId, status = null) {
        const query = new URLSearchParams();

        if (status !== null) {
            query.set('status', status);
        }

        const suffix = query.size ? `?${query.toString()}` : '';
        return requestGameJson(sessionPath(sessionId, `reactions${suffix}`));
    },

    openReaction(sessionId, payload) {
        return requestGameJson(sessionPath(sessionId, 'reactions'), { method: 'POST', body: payload });
    },

    decideReaction(sessionId, windowId, payload) {
        return requestGameJson(
            sessionPath(sessionId, `reactions/${encodeId(windowId)}/decision`),
            { method: 'POST', body: payload }
        );
    },

    rollDice(sessionId, payload, partyId = null) {
        const query = new URLSearchParams();

        if (partyId !== null) {
            encodeId(partyId);
            query.set('party_id', partyId.trim());
        }

        const suffix = query.size ? `?${query.toString()}` : '';
        return requestGameJson(sessionPath(sessionId, `roll${suffix}`), { method: 'POST', body: payload });
    },

    listRolls(sessionId, { limit = 100, offset = 0 } = {}) {
        if (!Number.isInteger(limit) || limit < 1 || limit > 500 || !Number.isInteger(offset) || offset < 0 || offset > 1000000) {
            throw new GameRequestError('Недопустимые параметры страницы журнала бросков.');
        }

        const query = new URLSearchParams({ limit: String(limit), offset: String(offset) });
        return requestGameJson(sessionPath(sessionId, `rolls?${query.toString()}`));
    },

    // ------------------------------------------------------------------ //
    //  Чат
    // ------------------------------------------------------------------ //

    listChats(sessionId) {
        return requestGameJson(sessionPath(sessionId, 'chats'));
    },

    createChat(sessionId, payload) {
        return requestGameJson(sessionPath(sessionId, 'chats'), { method: 'POST', body: payload });
    },

    deleteChat(sessionId, chatId) {
        return requestGameJson(sessionPath(sessionId, `chats/${encodeId(chatId)}`), { method: 'DELETE' });
    },

    listMessages(sessionId, chatId, { limit = 100, offset = 0 } = {}) {
        if (!Number.isInteger(limit) || limit < 1 || limit > 500 || !Number.isInteger(offset) || offset < 0 || offset > 1000000) {
            throw new GameRequestError('Недопустимые параметры страницы сообщений.');
        }

        const query = new URLSearchParams({ limit: String(limit), offset: String(offset) });
        return requestGameJson(sessionPath(sessionId, `chats/${encodeId(chatId)}/messages?${query.toString()}`));
    },

    postMessage(sessionId, chatId, payload) {
        return requestGameJson(sessionPath(sessionId, `chats/${encodeId(chatId)}/messages`), { method: 'POST', body: payload });
    },

    editMessage(sessionId, chatId, messageId, payload) {
        return requestGameJson(sessionPath(sessionId, `chats/${encodeId(chatId)}/messages/${encodeId(messageId)}`), { method: 'PATCH', body: payload });
    },

    deleteMessage(sessionId, chatId, messageId) {
        return requestGameJson(sessionPath(sessionId, `chats/${encodeId(chatId)}/messages/${encodeId(messageId)}`), { method: 'DELETE' });
    },

    // ------------------------------------------------------------------ //
    //  Откат сессии (ТЗ §8, ПР-24)
    // ------------------------------------------------------------------ //

    rollbackSession(sessionId, payload) {
        const messageId = payload?.before_message_id;

        if (typeof messageId !== 'string' || !messageId.trim()) {
            throw new GameRequestError('Не указано действие, к которому откатывается сессия.');
        }

        return requestGameJson(sessionPath(sessionId, 'rollback'), {
            method: 'POST',
            body: { before_message_id: messageId.trim() }
        });
    }
});
