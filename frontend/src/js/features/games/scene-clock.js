// frontend/src/js/features/games/scene-clock.js

import { sceneClockApi } from './scene-clock-api.js';
import {
    buildAdvancePayload,
    buildSetPayload,
    formatClock,
    validateClock
} from './scene-clock-values.js';
import { messageShower } from '../../shared/ui/message-box.js';

const initializedRoots = new WeakSet();

function errorText(error) {
    return error instanceof Error ? error.message : 'Не удалось выполнить операцию.';
}

function hasCsrfToken() {
    return Boolean(document.querySelector('meta[name="csrf-token"]')?.content);
}

function fillSelect(select, items, placeholder) {
    const fragment = document.createDocumentFragment();
    const empty = document.createElement('option');

    empty.value = '';
    empty.textContent = placeholder;
    fragment.append(empty);

    for (const item of items) {
        const option = document.createElement('option');

        option.value = item.value;
        option.textContent = item.label;
        fragment.append(option);
    }

    select.replaceChildren(fragment);
}

function shortId(value) {
    return typeof value === 'string' && value.length >= 8 ? value.slice(0, 8) : '—';
}

function initPanel(root) {
    if (initializedRoots.has(root)) return;

    const gameId = root.dataset.gameId;
    const message = root.querySelector('[data-scene-clock-message]');
    const refresh = root.querySelector('[data-scene-clock-refresh]');
    const mapSelect = root.querySelector('[data-scene-clock-map]');
    const sceneSelect = root.querySelector('[data-scene-clock-scene]');
    const value = root.querySelector('[data-scene-clock-value]');
    const reason = root.querySelector('[data-scene-clock-reason]');
    const advanceForm = root.querySelector('[data-scene-clock-advance]');
    const advanceSeconds = root.querySelector('[data-scene-clock-advance-seconds]');
    const advanceReason = root.querySelector('[data-scene-clock-advance-reason]');
    const setForm = root.querySelector('[data-scene-clock-set]');
    const setSeconds = root.querySelector('[data-scene-clock-set-seconds]');
    const setReason = root.querySelector('[data-scene-clock-set-reason]');
    const advanceFieldset = advanceForm?.querySelector('fieldset');
    const setFieldset = setForm?.querySelector('fieldset');

    if (!gameId || !message || !refresh || !mapSelect || !sceneSelect || !value || !reason
        || !advanceForm || !advanceSeconds || !advanceReason || !advanceFieldset
        || !setForm || !setSeconds || !setReason || !setFieldset) {
        return;
    }

    initializedRoots.add(root);

    const listeners = new AbortController();
    const options = { signal: listeners.signal };
    const showMessage = messageShower(message);

    const state = {
        maps: [],
        scenes: [],
        clock: null,
        busy: false,
        disposed: false
    };

    function isActive() {
        return !state.disposed && root.isConnected;
    }

    function selectedSceneId() {
        const id = sceneSelect.value ?? '';

        return id ? id : null;
    }

    function syncControls() {
        root.setAttribute('aria-busy', state.busy ? 'true' : 'false');

        const disabled = state.busy || !selectedSceneId();

        refresh.disabled = state.busy;
        mapSelect.disabled = state.busy;
        sceneSelect.disabled = state.busy || !state.maps.length;

        advanceFieldset.disabled = disabled;
        setFieldset.disabled = disabled;

        advanceForm.querySelectorAll('input, button').forEach((control) => {
            control.disabled = disabled;
        });

        setForm.querySelectorAll('input, button').forEach((control) => {
            control.disabled = disabled;
        });
    }

    function renderClock() {
        if (!state.clock) {
            value.textContent = 'Шкала не выбрана.';
            reason.textContent = '';
            setSeconds.value = '';
            return;
        }

        const elapsed = formatClock(state.clock.elapsedSeconds);

        value.textContent = `Прошло: ${elapsed}.`;
        reason.textContent = state.clock.lastReason ? `Последняя причина: ${state.clock.lastReason}.` : '';
        setSeconds.value = String(state.clock.elapsedSeconds);
    }

    function clearState() {
        state.clock = null;
        renderClock();
    }

    async function readClock() {
        const sceneId = selectedSceneId();

        if (!sceneId) return false;

        const data = await sceneClockApi.readClock(mapSelect.value, sceneId);

        if (!isActive()) return false;

        state.clock = validateClock(data, sceneId);
        renderClock();
        return true;
    }

    async function loadScenes(mapId) {
        state.scenes = [];
        fillSelect(sceneSelect, [], 'Сцена не выбрана');
        clearState();

        if (!mapId) {
            syncControls();
            return;
        }

        const scenes = await sceneClockApi.listScenes(mapId);

        if (!isActive()) return;

        state.scenes = Array.isArray(scenes) ? scenes : [];

        fillSelect(sceneSelect, state.scenes.map((scene) => ({
            value: scene.id,
            label: scene.title || `Сцена ${shortId(scene.id)}`
        })), 'Сцена не выбрана');
    }

    async function loadMaps() {
        state.maps = [];
        fillSelect(mapSelect, [], 'Карта не выбрана');
        await loadScenes(null);

        const maps = await sceneClockApi.listMapsForGame(gameId);

        if (!isActive()) return;

        state.maps = Array.isArray(maps) ? maps : [];

        fillSelect(mapSelect, state.maps.map((item) => ({
            value: item.id,
            label: item.title || `Карта ${shortId(item.id)}`
        })), 'Карта не выбрана');
    }

    async function loadState() {
        if (!isActive() || state.busy) return;

        state.busy = true;
        syncControls();
        showMessage('Загрузка шкалы времени…');

        try {
            await loadMaps();

            if (!isActive()) return;

            showMessage(state.maps.length
                ? 'Карты игры получены. Выберите сцену, чтобы увидеть шкалу времени.'
                : 'У этой игры нет карт: шкала времени сцены недоступна.');
        } catch (error) {
            if (!isActive()) return;

            clearState();
            showMessage(errorText(error), true);
        } finally {
            state.busy = false;

            if (isActive()) syncControls();
        }
    }

    async function submit(action, payload) {
        const sceneId = selectedSceneId();

        if (!isActive() || state.busy || !sceneId) return;

        if (!hasCsrfToken()) {
            showMessage('Не найден защитный токен. Перезагрузите страницу.', true);
            return;
        }

        state.busy = true;
        syncControls();
        showMessage('Сохранение шкалы времени…');

        try {
            const data = action === 'advance'
                ? await sceneClockApi.advanceClock(mapSelect.value, sceneId, payload)
                : await sceneClockApi.setClock(mapSelect.value, sceneId, payload);

            if (!isActive()) return;

            state.clock = validateClock(data, sceneId);
            renderClock();
            advanceSeconds.value = '';
            advanceReason.value = '';

            if (action === 'advance') {
                showMessage(`Время сцены продвинуто на ${formatClock(payload.seconds)}.`);
            } else {
                showMessage('Шкала времени сцены исправлена.');
            }
        } catch (error) {
            if (!isActive()) return;

            showMessage(errorText(error), true);
        } finally {
            state.busy = false;

            if (isActive()) syncControls();
        }
    }

    mapSelect.addEventListener('change', async () => {
        if (state.busy || !isActive()) return;

        state.busy = true;
        syncControls();

        try {
            await loadScenes(mapSelect.value || null);

            if (isActive()) showMessage('Сцены карты получены.');
        } catch (error) {
            if (!isActive()) return;

            clearState();
            showMessage(errorText(error), true);
        } finally {
            state.busy = false;

            if (isActive()) syncControls();
        }
    }, options);

    sceneSelect.addEventListener('change', async () => {
        if (state.busy || !isActive()) return;

        state.busy = true;
        syncControls();

        try {
            if (await readClock()) {
                showMessage('Шкала времени сцены получена.');
            }
        } catch (error) {
            if (!isActive()) return;

            clearState();
            showMessage(errorText(error), true);
        } finally {
            state.busy = false;

            if (isActive()) syncControls();
        }
    }, options);

    advanceForm.addEventListener('submit', (event) => {
        event.preventDefault();

        if (state.busy || !advanceForm.reportValidity()) return;

        let payload;

        try {
            payload = buildAdvancePayload({
                seconds: advanceSeconds.value,
                reason: advanceReason.value
            });
        } catch (error) {
            showMessage(errorText(error), true);
            return;
        }

        void submit('advance', payload);
    }, options);

    setForm.addEventListener('submit', (event) => {
        event.preventDefault();

        if (state.busy || !setForm.reportValidity()) return;

        let payload;

        try {
            payload = buildSetPayload({
                elapsedSeconds: setSeconds.value,
                reason: setReason.value
            });
        } catch (error) {
            showMessage(errorText(error), true);
            return;
        }

        if (!window.confirm('Заменить значение шкалы времени сцены? Предыдущее значение не сохранится.')) return;

        void submit('set', payload);
    }, options);

    refresh.addEventListener('click', () => void loadState(), options);

    root.addEventListener('htmx:beforeCleanupElement', (event) => {
        if (event.detail?.elt !== root || state.disposed) return;

        state.disposed = true;
        listeners.abort();
        initializedRoots.delete(root);
    }, options);

    syncControls();
    void loadState();
}

export function initSceneClock() {
    document.querySelectorAll('[data-scene-clock]').forEach(initPanel);
}
