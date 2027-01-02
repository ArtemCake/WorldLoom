// frontend/src/js/features/games/realtime-client.js

/**
 * SSE client for realtime game session updates.
 * 
 * Subscribes to game session events and dispatches them to registered handlers.
 * Handles reconnection with exponential backoff.
 */

const RECONNECT_DELAY_MS = 1000;
const MAX_RECONNECT_DELAY_MS = 30000;
const RECONNECT_BACKOFF_FACTOR = 2;

export class RealtimeClient {
    constructor(gameId) {
        this.gameId = gameId;
        this.eventSource = null;
        this.handlers = new Map();
        this.reconnectDelay = RECONNECT_DELAY_MS;
        this.shouldReconnect = true;
    }

    /**
     * Connect to SSE stream.
     */
    connect() {
        if (this.eventSource) {
            this.disconnect();
        }

        const url = `/games/${this.gameId}/events`;
        this.eventSource = new EventSource(url, { withCredentials: true });

        this.eventSource.onopen = () => {
            console.log('[Realtime] Connected to game events stream');
            this.reconnectDelay = RECONNECT_DELAY_MS;
        };

        this.eventSource.onmessage = (event) => {
            try {
                const data = JSON.parse(event.data);
                this.dispatchEvent(data.type, data.payload, data.timestamp);
            } catch (error) {
                console.error('[Realtime] Failed to parse event:', error);
            }
        };

        this.eventSource.onerror = (error) => {
            console.error('[Realtime] Connection error:', error);
            this.closeSource();

            if (this.shouldReconnect) {
                this.scheduleReconnect();
            }
        };
    }

    /**
     * Close the current EventSource without disabling reconnection.
     */
    closeSource() {
        if (this.eventSource) {
            this.eventSource.close();
            this.eventSource = null;
        }
    }

    /**
     * Disconnect from SSE stream.
     */
    disconnect() {
        this.shouldReconnect = false;
        this.closeSource();
    }

    /**
     * Schedule reconnection with exponential backoff.
     */
    scheduleReconnect() {
        if (!this.shouldReconnect) {
            return;
        }

        console.log(`[Realtime] Reconnecting in ${this.reconnectDelay}ms`);

        setTimeout(() => {
            if (this.shouldReconnect) {
                this.connect();
                this.reconnectDelay = Math.min(
                    this.reconnectDelay * RECONNECT_BACKOFF_FACTOR,
                    MAX_RECONNECT_DELAY_MS
                );
            }
        }, this.reconnectDelay);
    }

    /**
     * Register event handler.
     * 
     * @param {string} eventType - Event type (e.g., 'chat.message_created')
     * @param {Function} handler - Handler function (payload, timestamp) => void
     */
    on(eventType, handler) {
        if (!this.handlers.has(eventType)) {
            this.handlers.set(eventType, new Set());
        }
        this.handlers.get(eventType).add(handler);
    }

    /**
     * Unregister event handler.
     */
    off(eventType, handler) {
        const handlers = this.handlers.get(eventType);
        if (handlers) {
            handlers.delete(handler);
            
            if (handlers.size === 0) {
                this.handlers.delete(eventType);
            }
        }
    }

    /**
     * Dispatch event to registered handlers.
     */
    dispatchEvent(eventType, payload, timestamp) {
        const handlers = this.handlers.get(eventType);
        
        if (handlers) {
            for (const handler of handlers) {
                try {
                    handler(payload, timestamp);
                } catch (error) {
                    console.error(`[Realtime] Handler error for ${eventType}:`, error);
                }
            }
        }
    }
}

/**
 * Initialize realtime client for a game session page.
 * 
 * @param {string} gameId - Game ID from data attribute
 * @returns {RealtimeClient|null} Client instance or null if gameId is missing
 */
export function initRealtimeClient(gameId) {
    if (!gameId) {
        console.warn('[Realtime] Game ID is missing, realtime disabled');
        return null;
    }

    const client = new RealtimeClient(gameId);
    client.connect();

    return client;
}