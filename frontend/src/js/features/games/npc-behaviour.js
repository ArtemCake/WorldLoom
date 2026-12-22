// frontend/src/js/features/games/npc-behaviour.js

import { npcBehaviourApi } from './npc-behaviour-api.js';
import {
    buildKnowledgePayload,
    buildPayload,
    describeDecision,
    describeMessages,
    describePerception,
    describeStatus,
    formatRoute,
    NPC_MODE_LABELS,
    NPC_PROFILE_LABELS,
    validateBehaviour,
    validatePerception,
    validateStep
} from './npc-behaviour-values.js';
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

function selectedValue(select) {
    const value = select?.value ?? '';

    return value ? value : null;
}

function tokenLabel(token) {
    const name = typeof token.display_name === 'string' && token.display_name.trim()
        ? token.display_name.trim()
        : `Токен (${token.grid_x},${token.grid_y})`;

    return token.npc_id ? `${name} — НПС` : name;
}

function shortId(value) {
    return typeof value === 'string' && value.length >= 8 ? value.slice(0, 8) : '—';
}

function initPanel(root) {
    if (initializedRoots.has(root)) return;

    const gameId = root.dataset.gameId;
    const message = root.querySelector('[data-npc-behaviour-message]');
    const refresh = root.querySelector('[data-npc-behaviour-refresh]');
    const form = root.querySelector('[data-npc-behaviour-form]');
    const fieldset = form?.querySelector('fieldset');
    const mapSelect = root.querySelector('[data-npc-behaviour-map]');
    const sceneSelect = root.querySelector('[data-npc-behaviour-scene]');
    const npcSelect = root.querySelector('[data-npc-behaviour-npc]');
    const targetSelect = root.querySelector('[data-npc-behaviour-target]');
    const clearBox = root.querySelector('[data-npc-behaviour-clear]');
    const saveButton = root.querySelector('[data-npc-behaviour-save]');
    const stepButton = root.querySelector('[data-npc-behaviour-step]');
    const perceptionButton = root.querySelector('[data-npc-behaviour-perception]');
    const deleteButton = root.querySelector('[data-npc-behaviour-delete]');
    const result = root.querySelector('[data-npc-behaviour-result]');
    const empty = root.querySelector('[data-npc-behaviour-empty]');
    const table = root.querySelector('[data-npc-behaviour-table]');
    const body = root.querySelector('[data-npc-behaviour-body]');
    const knowledgeForm = root.querySelector('[data-npc-behaviour-knowledge]');
    const knowledgeKind = root.querySelector('[data-npc-behaviour-knowledge-kind]');
    const knowledgeText = root.querySelector('[data-npc-behaviour-knowledge-text-field]');
    const knowledgeTarget = root.querySelector('[data-npc-behaviour-knowledge-target-field]');
    const knowledgeTargetSelect = root.querySelector('[data-npc-behaviour-knowledge-target]');
    const knowledgeEmpty = root.querySelector('[data-npc-behaviour-knowledge-empty]');
    const knowledgeTable = root.querySelector('[data-npc-behaviour-knowledge-table]');
    const knowledgeBody = root.querySelector('[data-npc-behaviour-knowledge-body]');

    if (!gameId || !message || !refresh || !form || !fieldset || !mapSelect || !sceneSelect
        || !npcSelect || !targetSelect || !saveButton || !stepButton || !perceptionButton
        || !deleteButton || !result || !empty || !table || !body
        || !knowledgeForm || !knowledgeKind || !knowledgeText || !knowledgeTarget
        || !knowledgeTargetSelect || !knowledgeEmpty || !knowledgeTable || !knowledgeBody) {
        return;
    }

    initializedRoots.add(root);

    const listeners = new AbortController();
    const options = { signal: listeners.signal };
    const showMessage = messageShower(message);

    const state = {
        maps: [],
        scenes: [],
        tokens: [],
        behaviours: new Map(),
        knowledge: [],
        busy: false,
        disposed: false
    };

    function isActive() {
        return !state.disposed && root.isConnected;
    }

    function syncControls() {
        root.setAttribute('aria-busy', state.busy ? 'true' : 'false');

        const disabled = state.busy;

        refresh.disabled = disabled;
        fieldset.disabled = disabled;
        saveButton.disabled = disabled;
        stepButton.disabled = disabled;
        perceptionButton.disabled = disabled;
        deleteButton.disabled = disabled || !currentBehaviour();
        knowledgeForm.querySelectorAll('input, select, textarea, button').forEach((control) => {
            control.disabled = disabled || !currentBehaviour();
        });
    }

    function currentNpcId() {
        return selectedValue(npcSelect);
    }

    function currentSceneId() {
        return selectedValue(sceneSelect);
    }

    function currentBehaviour() {
        const npcId = currentNpcId();

        return npcId ? state.behaviours.get(npcId) ?? null : null;
    }

    function applyBehaviour(behaviour) {
        form.elements.mode.value = behaviour.mode;
        form.elements.profile.value = behaviour.profile;
        form.elements.perception_radius.value = String(behaviour.perception_radius);
        form.elements.hearing_radius.value = String(behaviour.hearing_radius ?? 0);
        form.elements.route.value = formatRoute(behaviour.route_json);

        const targetId = behaviour.target_token_id ?? '';
        const available = state.tokens.some((token) => token.id === targetId);

        form.elements.target_token_id.value = available ? targetId : '';
        clearBox.checked = false;
        targetSelect.disabled = false;

        result.textContent = behaviour.last_decision_json
            ? `Сохранённое решение: ${describeDecision(behaviour.last_decision_json)} Состояние: ${describeStatus(behaviour.status)}.`
            : `Настройка получена. Состояние: ${describeStatus(behaviour.status)}.`;

        if (targetId && !available) {
            result.textContent += ' Цель настроена на токен другой сцены: в списке её нет, при сохранении она не меняется.';
        }
    }

    /**
     * Сброс именно полей настройки: выбор карты, сцены и НПС хранится вне
     * формы, а `form.reset()` вернул бы их к первому пункту списка.
     */
    function clearForm() {
        form.elements.mode.value = 'manual';
        form.elements.profile.value = 'idle';
        form.elements.perception_radius.value = '6';
        form.elements.hearing_radius.value = '0';
        form.elements.route.value = '';
        form.elements.target_token_id.value = '';
        clearBox.checked = false;
        targetSelect.disabled = false;
        result.textContent = '';
    }

    async function loadScenes(mapId) {
        state.scenes = [];
        state.tokens = [];

        fillSelect(sceneSelect, [], 'Сцена не выбрана');
        fillSelect(npcSelect, [], 'НПС не выбран');
        fillSelect(targetSelect, [], 'Цель не выбрана');

        if (!mapId) return;

        const scenes = await npcBehaviourApi.listScenes(mapId);

        if (!isActive()) return;

        state.scenes = Array.isArray(scenes) ? scenes : [];

        fillSelect(sceneSelect, state.scenes.map((scene) => ({
            value: scene.id,
            label: scene.title || `Сцена ${shortId(scene.id)}`
        })), 'Сцена не выбрана');
    }

    async function loadTokens(mapId, sceneId) {
        state.tokens = [];

        fillSelect(npcSelect, [], 'НПС не выбран');
        fillSelect(targetSelect, [], 'Цель не выбрана');
        fillSelect(knowledgeTargetSelect, [], 'Токен не выбран');

        if (!mapId || !sceneId) return;

        const tokens = await npcBehaviourApi.listSceneTokens(mapId, sceneId);

        if (!isActive()) return;

        state.tokens = Array.isArray(tokens) ? tokens : [];

        const npcs = state.tokens.filter((token) => Boolean(token.npc_id));

        fillSelect(npcSelect, npcs.map((token) => ({
            value: token.npc_id,
            label: tokenLabel(token)
        })), 'НПС не выбран');

        fillSelect(targetSelect, state.tokens.map((token) => ({
            value: token.id,
            label: tokenLabel(token)
        })), 'Цель не выбрана');

        fillSelect(knowledgeTargetSelect, state.tokens.map((token) => ({
            value: token.id,
            label: tokenLabel(token)
        })), 'Токен не выбран');
    }

    function renderTable() {
        const fragment = document.createDocumentFragment();

        for (const behaviour of state.behaviours.values()) {
            const row = document.createElement('tr');

            const npc = document.createElement('td');
            npc.textContent = `НПС ${shortId(behaviour.npc_id)}`;

            const mode = document.createElement('td');
            mode.textContent = NPC_MODE_LABELS[behaviour.mode] ?? behaviour.mode;

            const profile = document.createElement('td');
            profile.textContent = NPC_PROFILE_LABELS[behaviour.profile] ?? behaviour.profile;

            const status = document.createElement('td');
            status.textContent = describeStatus(behaviour.status);

            const radius = document.createElement('td');
            radius.textContent = `${behaviour.perception_radius} / ${behaviour.hearing_radius ?? 0}`;

            const route = document.createElement('td');
            route.textContent = formatRoute(behaviour.route_json) || '—';

            const actions = document.createElement('td');
            const load = document.createElement('button');

            load.type = 'button';
            load.className = 'btn btn-outline-primary';
            load.textContent = 'Загрузить в форму';
            load.addEventListener('click', () => {
                if (state.busy) return;

                clearForm();
                applyBehaviour(behaviour);
                showMessage('Настройка загружена в форму.');
            }, options);

            actions.append(load);
            row.append(npc, mode, profile, status, radius, route, actions);
            fragment.append(row);
        }

        body.replaceChildren(fragment);
        table.hidden = state.behaviours.size === 0;
        empty.hidden = state.behaviours.size !== 0;
    }

    async function loadBehaviours() {
        const behaviours = await npcBehaviourApi.listBehaviours(gameId);

        if (!isActive()) return;

        state.behaviours = new Map(
            (Array.isArray(behaviours) ? behaviours : []).map((item) => [item.npc_id, item])
        );

        renderTable();

        if (!currentNpcId() || !state.behaviours.has(currentNpcId())) {
            state.knowledge = [];
            renderKnowledge();
        }
    }

    function renderKnowledge() {
        const fragment = document.createDocumentFragment();

        for (const item of state.knowledge) {
            const row = document.createElement('tr');

            const kind = document.createElement('td');
            kind.textContent = item.kind === 'target_position' ? 'Позиция цели' : 'Заметка';

            const content = document.createElement('td');
            const payload = item.payload_json ?? {};

            content.textContent = item.kind === 'target_position'
                ? `Токен ${shortId(payload.token_id)} на (${payload.grid_x},${payload.grid_y})`
                : String(payload.text ?? '—');

            const actions = document.createElement('td');
            const remove = document.createElement('button');

            remove.type = 'button';
            remove.className = 'btn btn-danger';
            remove.textContent = 'Удалить';
            remove.addEventListener('click', () => void removeKnowledge(item.id), options);

            actions.append(remove);
            row.append(kind, content, actions);
            fragment.append(row);
        }

        knowledgeBody.replaceChildren(fragment);
        knowledgeTable.hidden = state.knowledge.length === 0;
        knowledgeEmpty.hidden = state.knowledge.length !== 0;
    }

    async function loadKnowledge() {
        const npcId = currentNpcId();

        state.knowledge = [];

        if (!npcId || !state.behaviours.has(npcId)) {
            renderKnowledge();

            return;
        }

        const items = await npcBehaviourApi.listKnowledge(gameId, npcId);

        if (!isActive()) return;

        state.knowledge = Array.isArray(items) ? items : [];
        renderKnowledge();
    }

    function syncKnowledgeFields() {
        const position = knowledgeKind.value === 'target_position';

        knowledgeText.hidden = position;
        knowledgeTarget.hidden = !position;
        knowledgeTargetSelect.disabled = !position;
    }

    async function saveKnowledge() {
        const npcId = currentNpcId();

        if (!npcId || !state.behaviours.has(npcId)) {
            showMessage('Сначала сохраните настройку поведения для выбранного НПС.', true);
            return;
        }

        let payload;

        try {
            payload = buildKnowledgePayload({
                kind: knowledgeKind.value === 'target_position' ? 'target_position' : 'note',
                targetTokenId: knowledgeTargetSelect.value,
                text: knowledgeForm.elements.text.value
            });
        } catch (error) {
            showMessage(errorText(error), true);
            return;
        }

        await run('Передача знания', async () => {
            const data = await npcBehaviourApi.addKnowledge(gameId, npcId, payload);

            if (!isActive()) return;

            if (!data || typeof data !== 'object' || !data.id) {
                throw new Error('Сервер вернул знание НПС в неподдерживаемом виде.');
            }

            knowledgeForm.elements.text.value = '';
            knowledgeTargetSelect.value = '';

            await loadKnowledge();
            await loadBehaviours();

            const behaviour = state.behaviours.get(npcId);

            if (behaviour) applyBehaviour(behaviour);

            showMessage('Знание передано НПС.');
        });
    }

    async function removeKnowledge(knowledgeId) {
        const npcId = currentNpcId();

        if (!npcId || !knowledgeId) return;

        if (!window.confirm('Удалить это знание НПС?')) return;

        await run('Удаление знания', async () => {
            await npcBehaviourApi.deleteKnowledge(gameId, npcId, knowledgeId);

            if (!isActive()) return;

            await loadKnowledge();
            showMessage('Знание удалено.');
        });
    }

    async function run(label, task) {
        if (state.busy) return false;

        if (!hasCsrfToken()) {
            showMessage('Не найден защитный токен. Перезагрузите страницу.', true);
            return false;
        }

        state.busy = true;
        syncControls();
        showMessage(`${label}…`);

        try {
            await task();

            return true;
        } catch (error) {
            if (isActive()) {
                showMessage(errorText(error), true);
            }

            return false;
        } finally {
            state.busy = false;

            if (isActive()) syncControls();
        }
    }

    async function refreshAll() {
        await run('Загрузка настроек поведения', async () => {
            await loadBehaviours();
            await loadKnowledge();

            const behaviour = currentBehaviour();

            clearForm();

            if (behaviour) applyBehaviour(behaviour);

            showMessage('Список настроенного поведения получен.');
        });
    }

    async function saveBehaviour() {
        const npcId = currentNpcId();

        if (!npcId) {
            showMessage('Выберите НПС, размещённый на сцене.', true);
            return;
        }

        const existing = state.behaviours.get(npcId) ?? null;
        let payload;

        try {
            payload = buildPayload(new FormData(form), {
                sceneId: currentSceneId(),
                create: existing === null
            });
        } catch (error) {
            showMessage(errorText(error), true);
            return;
        }

        await run(existing ? 'Сохранение настройки' : 'Создание настройки', async () => {
            const data = existing
                ? await npcBehaviourApi.updateBehaviour(gameId, npcId, payload)
                : await npcBehaviourApi.createBehaviour(gameId, npcId, payload);

            if (!isActive()) return;

            validateBehaviour(data, gameId);

            state.behaviours.set(npcId, data);
            renderTable();
            applyBehaviour(data);

            showMessage(existing ? 'Настройка сохранена.' : 'Настройка создана.');
        });
    }

    async function stepBehaviour() {
        const npcId = currentNpcId();

        if (!npcId || !state.behaviours.has(npcId)) {
            showMessage('Сначала сохраните настройку поведения для выбранного НПС.', true);
            return;
        }

        await run('Шаг автоматики', async () => {
            const data = await npcBehaviourApi.stepBehaviour(gameId, npcId);

            if (!isActive()) return;

            validateStep(data);

            const messages = describeMessages(data.messages);
            const suffix = messages ? ` ${messages}.` : '';

            result.textContent = `Состояние: ${describeStatus(data.status)}. ${describeDecision(data.decision)} ${describePerception(data.perception)}${suffix}`;

            await loadBehaviours();
            showMessage('Шаг автоматики выполнен.');
        });
    }

    async function showPerception() {
        const npcId = currentNpcId();

        if (!npcId || !state.behaviours.has(npcId)) {
            showMessage('Сначала сохраните настройку поведения для выбранного НПС.', true);
            return;
        }

        await run('Чтение восприятия', async () => {
            const data = await npcBehaviourApi.readPerception(gameId, npcId);

            if (!isActive()) return;

            validatePerception(data);

            result.textContent = describePerception(data);
            showMessage('Снимок восприятия получен.');
        });
    }

    async function removeBehaviour() {
        const npcId = currentNpcId();
        const behaviour = state.behaviours.get(npcId);

        if (!behaviour) {
            showMessage('У выбранного НПС нет настроенного поведения.', true);
            return;
        }

        if (!window.confirm('Удалить настройку поведения НПС? Память о цели и маршрут будут потеряны.')) {
            return;
        }

        await run('Удаление настройки', async () => {
            await npcBehaviourApi.deleteBehaviour(gameId, npcId);

            if (!isActive()) return;

            state.behaviours.delete(npcId);
            renderTable();
            clearForm();

            showMessage('Настройка удалена.');
        });
    }

    mapSelect.addEventListener('change', () => {
        void run('Загрузка сцен карты', async () => {
            await loadScenes(selectedValue(mapSelect));
            await loadTokens(null, null);
            showMessage('Сцены карты получены.');
        });
    }, options);

    sceneSelect.addEventListener('change', () => {
        void run('Загрузка токенов сцены', async () => {
            await loadTokens(selectedValue(mapSelect), currentSceneId());
            showMessage('Токены сцены получены.');
        });
    }, options);

    npcSelect.addEventListener('change', () => {
        const behaviour = currentBehaviour();

        clearForm();

        if (behaviour) {
            applyBehaviour(behaviour);
        }

        syncControls();
        void loadKnowledge();
    }, options);

    knowledgeKind.addEventListener('change', syncKnowledgeFields, options);

    knowledgeForm.addEventListener('submit', (event) => {
        event.preventDefault();

        if (state.busy) return;

        void saveKnowledge();
    }, options);

    clearBox.addEventListener('change', () => {
        targetSelect.disabled = clearBox.checked;

        if (clearBox.checked) {
            targetSelect.value = '';
        }
    }, options);

    form.addEventListener('submit', (event) => {
        event.preventDefault();

        if (state.busy) return;

        if (!form.reportValidity()) return;

        void saveBehaviour();
    }, options);

    stepButton.addEventListener('click', () => void stepBehaviour(), options);
    perceptionButton.addEventListener('click', () => void showPerception(), options);
    deleteButton.addEventListener('click', () => void removeBehaviour(), options);

    refresh.addEventListener('click', () => void refreshAll(), options);

    root.addEventListener('htmx:beforeCleanupElement', (event) => {
        if (event.detail?.elt !== root || state.disposed) return;

        state.disposed = true;
        listeners.abort();
        initializedRoots.delete(root);
    }, options);

    syncKnowledgeFields();
    renderKnowledge();

    void run('Загрузка карт игры', async () => {
        const maps = await npcBehaviourApi.listMapsForGame(gameId);

        if (!isActive()) return;

        state.maps = Array.isArray(maps) ? maps : [];

        fillSelect(mapSelect, state.maps.map((item) => ({
            value: item.id,
            label: item.title || `Карта ${shortId(item.id)}`
        })), 'Карта не выбрана');

        await loadBehaviours();

        showMessage('Выберите карту, сцену и НПС.');
    });
}

export function initNpcBehaviour() {
    document.querySelectorAll('[data-npc-behaviour]').forEach(initPanel);
}