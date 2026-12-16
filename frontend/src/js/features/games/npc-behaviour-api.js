// frontend/src/js/features/games/npc-behaviour-api.js

/**
 * Запросы панели поведения НПС.
 *
 * Настройки поведения живут в модуле игр, а размещение НПС — на сценах карт,
 * поэтому панель читает и те, и другие маршруты.
 */

import { GameRequestError, requestGameJson } from './game-http.js';

function encodeId(value, label) {
    if (typeof value !== 'string' || !value.trim()) {
        throw new GameRequestError(`Не указан идентификатор: ${label}.`);
    }

    return encodeURIComponent(value.trim());
}

function behaviourPath(gameId, npcId, suffix = '') {
    const game = encodeId(gameId, 'игра');
    const npc = encodeId(npcId, 'НПС');

    return `/games/${game}/npcs/${npc}/behaviour${suffix}`;
}

export const npcBehaviourApi = Object.freeze({
    listMapsForGame(gameId) {
        return requestGameJson(`/maps/by-game/${encodeId(gameId, 'игра')}`);
    },

    listScenes(mapId) {
        return requestGameJson(`/maps/${encodeId(mapId, 'карта')}/scenes`);
    },

    listSceneTokens(mapId, sceneId) {
        return requestGameJson(
            `/maps/${encodeId(mapId, 'карта')}/scenes/${encodeId(sceneId, 'сцена')}/tokens`
        );
    },

    listBehaviours(gameId) {
        return requestGameJson(`/games/${encodeId(gameId, 'игра')}/npc-behaviours`);
    },

    createBehaviour(gameId, npcId, payload) {
        return requestGameJson(behaviourPath(gameId, npcId), { method: 'POST', body: payload });
    },

    updateBehaviour(gameId, npcId, payload) {
        return requestGameJson(behaviourPath(gameId, npcId), { method: 'PATCH', body: payload });
    },

    deleteBehaviour(gameId, npcId) {
        return requestGameJson(behaviourPath(gameId, npcId), { method: 'DELETE' });
    },

    readPerception(gameId, npcId) {
        return requestGameJson(behaviourPath(gameId, npcId, '/perception'));
    },

    stepBehaviour(gameId, npcId) {
        return requestGameJson(behaviourPath(gameId, npcId, '/step'), { method: 'POST' });
    },

    listKnowledge(gameId, npcId) {
        return requestGameJson(behaviourPath(gameId, npcId, '/knowledge'));
    },

    addKnowledge(gameId, npcId, payload) {
        return requestGameJson(behaviourPath(gameId, npcId, '/knowledge'), {
            method: 'POST', body: payload
        });
    },

    deleteKnowledge(gameId, npcId, knowledgeId) {
        return requestGameJson(
            behaviourPath(gameId, npcId, `/knowledge/${encodeId(knowledgeId, 'знание')}`),
            { method: 'DELETE' }
        );
    }
});