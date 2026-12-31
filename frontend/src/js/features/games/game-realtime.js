// frontend/src/js/features/games/game-realtime.js

/**
 * Initialize realtime client for game play page.
 * 
 * Sets up SSE connection and event handlers for chat, combat, and map updates.
 */

import { initRealtimeClient } from './realtime-client.js';

const initializedRoots = new WeakSet();

export function initGameRealtime() {
    document.querySelectorAll('[data-game-play]').forEach(initPanel);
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

    // Handle chat messages.
    client.on('chat.message_created', (payload) => {
        console.log('[GameRealtime] New chat message:', payload);
        // TODO: Update chat UI when message is received.
        // For now, just log. Full integration requires access to chat panel state.
    });

    // Handle combat state changes.
    client.on('combat.state_changed', (payload) => {
        console.log('[GameRealtime] Combat state changed:', payload);
        // TODO: Update combat UI when state changes.
    });

    // Handle token movements.
    client.on('map.token_moved', (payload) => {
        console.log('[GameRealtime] Token moved:', payload);
        // TODO: Update map when token moves.
    });

    // Handle session state changes.
    client.on('session.state_changed', (payload) => {
        console.log('[GameRealtime] Session state changed:', payload);
        // TODO: Update session UI when state changes.
    });

    // Cleanup on page unload.
    const cleanup = () => {
        client.disconnect();
    };

    window.addEventListener('beforeunload', cleanup, { once: true });
    root.addEventListener('htmx:beforeCleanupElement', cleanup, { once: true });
}