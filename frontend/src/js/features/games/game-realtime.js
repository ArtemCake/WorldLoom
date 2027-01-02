// frontend/src/js/features/games/game-realtime.js

/**
 * Initialize realtime client for game play page.
 * 
 * Sets up SSE connection and bridges game events to panel modules
 * through document-level CustomEvents (see sessions/session-*-events.js
 * and the listeners inside each session panel).
 */

import { initRealtimeClient } from './realtime-client.js';
import { notifySessionTokensChangedFor } from './sessions/session-token-events.js';

/** Панель чата добавляет сообщение канала (detail: {chat_id, message}). */
export const CHAT_MESSAGE_EVENT = 'worldloom:chat-message';
/** Панель боя перезагружает очередь, события и исходы (detail: {session_id, action}). */
export const COMBAT_CHANGED_EVENT = 'worldloom:combat-changed';
/** Панель управления сессией показывает подсказку об изменении (detail: {session_id, action}). */
export const SESSION_CHANGED_EVENT = 'worldloom:session-changed';

const initializedRoots = new WeakSet();

export function initGameRealtime() {
    document.querySelectorAll('[data-game-play]').forEach(initPanel);
}

function dispatchGameEvent(name, payload) {
    document.dispatchEvent(new CustomEvent(name, { detail: payload }));
}

function initPanel(root) {
    if (initializedRoots.has(root)) return;
    initializedRoots.add(root);

    const gameId = root.dataset.gameId;
    if (!gameId) {
        console.warn('[GameRealtime] Game ID is missing');
        return;
    }

    const client = initRealtimeClient(gameId);
    if (!client) {
        return;
    }

    // Чат: сообщение нового канала передаётся панели чата сессии.
    client.on('chat.message_created', (payload) => {
        dispatchGameEvent(CHAT_MESSAGE_EVENT, payload);
    });

    // Бой: панели очереди, событий правил и исходов перезагружаются.
    client.on('combat.state_changed', (payload) => {
        dispatchGameEvent(COMBAT_CHANGED_EVENT, payload);
    });

    // Токены: список токенов сессии перезагружается существующим
    // механизмом worldloom:session-tokens-changed (фильтр по сессии).
    client.on('map.token_moved', (payload) => {
        notifySessionTokensChangedFor(payload?.session_id);
    });

    // Сессия: панель управления показывает подсказку об изменении.
    client.on('session.state_changed', (payload) => {
        dispatchGameEvent(SESSION_CHANGED_EVENT, payload);
    });

    // Cleanup on page unload.
    const cleanup = () => {
        client.disconnect();
    };

    window.addEventListener('beforeunload', cleanup, { once: true });
    root.addEventListener('htmx:beforeCleanupElement', cleanup, { once: true });
}