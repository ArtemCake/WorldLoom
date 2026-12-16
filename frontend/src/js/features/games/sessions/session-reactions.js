// frontend/src/js/features/games/sessions/session-reactions.js

import { gameStateApi, GameStateApiError } from './../game-state-api.js';
import { validateCombatState } from './../combat-values.js';
import {
    buildDecisionPayload,
    buildReactionPayload,
    describeReaction,
    validateReactionList,
    validateReactionWindow
} from './../combat-reactions-values.js';
import { messageShower } from '../../../shared/ui/message-box.js';

const initializedRoots = new WeakSet();
const REJECTED_STATUSES = new Set([400, 401, 403, 404, 409, 413, 415, 422]);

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

function renderList(list, empty, windows) {
    const fragment = document.createDocumentFragment();

    for (const window of windows) {
        const item = document.createElement('li');
        const label = document.createElement('span');

        label.textContent = describeReaction(window);
        item.append(label);

        if (window.status === 'pending') {
            const actions = document.createElement('span');
            const accept = document.createElement('button');
            const decline = document.createElement('button');

            accept.type = 'button';
            accept.className = 'btn btn-outline-primary';
            accept.textContent = 'Принять';
            accept.dataset.reactionAccept = window.id;

            decline.type = 'button';
            decline.className = 'btn btn-outline-danger';
            decline.textContent = 'Отклонить';
            decline.dataset.reactionDecline = window.id;

            actions.append(accept, decline);
            item.append(actions);
        }

        fragment.append(item);
    }

    list.replaceChildren(fragment);
    empty.hidden = windows.length > 0;
}

function initPanel(root) {
    if (initializedRoots.has(root)) return;

    const sessionId = root.dataset.sessionId;
    const message = root.querySelector('[data-reactions-message]');
    const refresh = root.querySelector('[data-reactions-refresh]');
    const list = root.querySelector('[data-reactions-list]');
    const empty = root.querySelector('[data-reactions-empty]');
    const form = root.querySelector('[data-reactions-form]');
    const reactor = root.querySelector('[data-reactions-reactor]');
    const trigger = root.querySelector('[data-reactions-trigger]');
    const mode = root.querySelector('[data-reactions-mode]');
    const decisionField = root.querySelector('[data-reactions-decision-field]');
    const decision = root.querySelector('[data-reactions-decision]');
    const submit = root.querySelector('[data-reactions-submit]');
    const fieldset = form?.querySelector('fieldset');

    if (!sessionId || !message || !refresh || !list || !empty || !form || !fieldset || !reactor
        || !trigger || !mode || !decisionField || !decision || !submit) {
        return;
    }

    initializedRoots.add(root);

    const listeners = new AbortController();
    const options = { signal: listeners.signal };
    const showMessage = messageShower(message);

    const state = {
        windows: [],
        combatActive: false,
        busy: false,
        disposed: false
    };

    function isActive() {
        return !state.disposed && root.isConnected;
    }

    function syncControls() {
        root.setAttribute('aria-busy', state.busy ? 'true' : 'false');

        const disabled = state.busy || !state.combatActive;

        refresh.disabled = state.busy;
        fieldset.disabled = disabled;
        form.querySelectorAll('input, select, textarea, button').forEach((control) => {
            control.disabled = disabled;
        });

        root.querySelectorAll('[data-reaction-accept], [data-reaction-decline]').forEach((control) => {
            control.disabled = state.busy || !state.combatActive;
        });
    }

    function syncMode() {
        const automatic = mode.value === 'automatic';

        decisionField.hidden = !automatic;
        decision.required = automatic;
    }

    function applyCombat(order) {
        state.combatActive = Boolean(order.length);

        fillSelect(reactor, order
            .filter((entry) => typeof entry.name === 'string' && entry.name.trim())
            .map((entry) => ({ value: entry.name, label: entry.name })), 'Участник не выбран');
    }

    function clearState() {
        state.windows = [];
        state.combatActive = false;
        list.replaceChildren();
        empty.hidden = false;
        fillSelect(reactor, [], 'Участник не выбран');
    }

    async function readState() {
        const [combat, windows] = await Promise.all([
            gameStateApi.getCombatState(sessionId),
            gameStateApi.listReactions(sessionId)
        ]);

        if (!isActive()) return false;

        const current = validateCombatState(combat, sessionId);

        applyCombat(current.combat_active ? current.turn_order : []);
        state.windows = validateReactionList(windows, sessionId);
        renderList(list, empty, state.windows);
        return true;
    }

    async function loadState() {
        if (!isActive() || state.busy) return;

        state.busy = true;
        syncControls();
        showMessage('Загрузка окон реакций…');

        try {
            if (await readState()) {
                showMessage(state.windows.length
                    ? `Окон реакций: ${state.windows.length}.`
                    : 'Окон реакций нет.');
            }
        } catch (error) {
            if (!isActive()) return;

            clearState();
            showMessage(errorText(error), true);
        } finally {
            state.busy = false;

            if (isActive()) syncControls();
        }
    }

    async function send(action, payload) {
        if (!isActive() || state.busy || !state.combatActive) return;

        if (!hasCsrfToken()) {
            showMessage('Не найден защитный токен. Перезагрузите страницу.', true);
            return;
        }

        state.busy = true;
        syncControls();
        showMessage('Сохранение окна реакции…');

        try {
            if (action === 'open') {
                const opened = validateReactionWindow(
                    await gameStateApi.openReaction(sessionId, payload), sessionId
                );

                state.windows = [...state.windows, opened];
            } else {
                const updated = validateReactionWindow(
                    await gameStateApi.decideReaction(sessionId, payload.windowId, payload.body), sessionId
                );

                state.windows = state.windows.map((item) => (item.id === updated.id ? updated : item));
            }

            if (!isActive()) return;

            renderList(list, empty, state.windows);
            form.reset();
            decisionField.hidden = true;
            showMessage('Окно реакции сохранено.');

            if (await readState()) {
                showMessage('Окно реакции сохранено. Список перечитан с сервера.');
            }
        } catch (error) {
            if (!isActive()) return;

            const rejected = error instanceof GameStateApiError && REJECTED_STATUSES.has(error.status);

            if (rejected) {
                showMessage(`${errorText(error)} Перед следующей операцией нажмите «Обновить окна».`, true);
            } else {
                showMessage(
                    `${errorText(error)} Операция могла сохраниться. Нажмите «Обновить окна» и проверьте результат.`,
                    true
                );
            }
        } finally {
            state.busy = false;

            if (isActive()) syncControls();
        }
    }

    form.addEventListener('submit', (event) => {
        event.preventDefault();

        if (state.busy || !state.combatActive || !form.reportValidity()) return;

        let payload;

        try {
            payload = buildReactionPayload({
                reactor: reactor.value,
                trigger: trigger.value,
                mode: mode.value,
                decision: decision.value
            });
        } catch (error) {
            showMessage(errorText(error), true);
            return;
        }

        void send('open', payload);
    }, options);

    mode.addEventListener('change', syncMode, options);

    root.addEventListener('click', (event) => {
        const target = event.target;

        if (!(target instanceof HTMLElement) || state.busy || !state.combatActive) return;

        const accept = target.closest('[data-reaction-accept]');
        const decline = target.closest('[data-reaction-decline]');

        if (!accept && !decline) return;

        const windowId = (accept ?? decline).dataset.reactionAccept ?? (accept ?? decline).dataset.reactionDecline;
        const current = state.windows.find((item) => item.id === windowId);

        if (!current) return;

        if (accept && !window.confirm(`Принять реакцию «${current.reactor}» и продолжить бой?`)) return;
        if (decline && !window.confirm(`Отклонить реакцию «${current.reactor}» и продолжить бой?`)) return;

        void send('decide', { windowId, body: buildDecisionPayload({ accepted: Boolean(accept) }) });
    }, options);

    refresh.addEventListener('click', () => void loadState(), options);

    root.addEventListener('htmx:beforeCleanupElement', (event) => {
        if (event.detail?.elt !== root || state.disposed) return;

        state.disposed = true;
        listeners.abort();
        initializedRoots.delete(root);
    }, options);

    syncMode();
    void loadState();
}

export function initSessionReactions() {
    document.querySelectorAll('[data-session-reactions]').forEach(initPanel);
}
