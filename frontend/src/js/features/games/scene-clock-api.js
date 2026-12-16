// frontend/src/js/features/games/scene-clock-api.js

/**
 * Запросы шкалы времени сцены (ТЗ §6.4, ПР-17).
 *
 * Шкала привязана к сцене карты, поэтому адрес строится от карты и сцены.
 * Панель на игровом столе берёт карты игры и их сцены теми же маршрутами,
 * что и панель поведения НПС.
 */

import { GameRequestError, requestGameJson } from './game-http.js';

function encodeId(value, label) {
    if (typeof value !== 'string' || !value.trim()) {
        throw new GameRequestError(`Не указан идентификатор: ${label}.`);
    }

    return encodeURIComponent(value.trim());
}

function clockPath(mapId, sceneId, suffix = '') {
    return `/maps/${encodeId(mapId, 'карта')}/scenes/${encodeId(sceneId, 'сцена')}/clock${suffix}`;
}

export const sceneClockApi = Object.freeze({
    listMapsForGame(gameId) {
        return requestGameJson(`/maps/by-game/${encodeId(gameId, 'игра')}`);
    },

    listScenes(mapId) {
        return requestGameJson(`/maps/${encodeId(mapId, 'карта')}/scenes`);
    },

    readClock(mapId, sceneId) {
        return requestGameJson(clockPath(mapId, sceneId));
    },

    advanceClock(mapId, sceneId, payload) {
        return requestGameJson(clockPath(mapId, sceneId, '/advance'), { method: 'POST', body: payload });
    },

    setClock(mapId, sceneId, payload) {
        return requestGameJson(clockPath(mapId, sceneId), { method: 'PUT', body: payload });
    }
});
