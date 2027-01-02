// frontend/src/js/features/games/sessions/session-combat.js

import { gameStateApi, GameStateApiError } from './../game-state-api.js';
import { MAX_ROUND_SECONDS, readCombatants, readInitiativeRoll, readOrderSort, readRoundDuration, validateCombatState } from './../combat-values.js';
import {
    buildCombatEventDecision,
    buildCombatEventPayload,
    describeCombatEvent,
    readCombatEventCode,
    readCombatEventNote,
    validateCombatEventList
} from './../combat-events-values.js';
import {
    buildCombatOutcomeDecision,
    buildCombatOutcomePayload,
    describeCombatOutcome,
    readCombatOutcomeCode,
    readCombatOutcomeNote,
    readCombatOutcomeSideKey,
    validateCombatOutcomeList
} from './../combat-outcomes-values.js';
import {messageShower} from '../../../shared/ui/message-box.js';

const initializedRoots = new WeakSet();
const REJECTED_STATUSES = new Set([400, 401, 403, 404, 409, 413, 415, 422]);

function durationText(seconds) {
    if (seconds === null || seconds === undefined) {
        return 'срок раунда не задан';
    }

    return `раунд ${seconds} с`;
}

function renderState(status, round, list, state) {
    const fragment = document.createDocumentFragment();
    const active = state.session_active && state.combat_active;

    state.turn_order.forEach((entry, index) => {
        const item = document.createElement('li');
        const name = entry.name?.trim() || `Участник ${index + 1}`;
        const initiative = entry.initiative === null ? 'не указана' : String(entry.initiative);

        item.textContent = `${name} — инициатива: ${initiative}`;

        if (index === state.current_index) {
            if (active) {
                const marker = document.createElement('strong');

                marker.textContent = ' — текущий ход';
                item.setAttribute('aria-current', 'step');
                item.append(marker);
            } else {
                item.append(' — сохранённая позиция');
            }
        }

        fragment.append(item);
    });

    list.replaceChildren(fragment);
    round.hidden = !state.hasTracker;
    round.textContent = state.hasTracker
        ? `Раунд: ${state.round_number} (${durationText(state.round_duration_seconds)})`
        : '';

    if (!state.hasTracker) {
        status.textContent = state.session_active
            ? 'Сохранённой очереди нет. Можно подготовить новый бой.'
            : 'Сессия завершена. Сохранённой очереди нет.';
    } else if (!state.session_active) {
        status.textContent = 'Сессия завершена. Показана сохранённая очередь.';
    } else if (!state.combat_active) {
        status.textContent = 'Сохранённая очередь неактивна. Перед новым боем её необходимо удалить.';
    } else {
        status.textContent = state.turn_order.length ? 'Бой идёт.' : 'Бой активен, но очередь пуста.';
    }
}

function initPanel(root) {
    if (initializedRoots.has(root)) return;

    const sessionId = root.dataset.sessionId;
    const refresh = root.querySelector('[data-combat-refresh]');
    const status = root.querySelector('[data-combat-status]');
    const message = root.querySelector('[data-combat-message]');
    const round = root.querySelector('[data-combat-round]');
    const list = root.querySelector('[data-combat-order]');
    const form = root.querySelector('[data-combat-start-form]');
    const fieldset = form?.querySelector('fieldset');
    const next = root.querySelector('[data-combat-next]');
    const end = root.querySelector('[data-combat-end]');
    const durationForm = root.querySelector('[data-combat-duration-form]');
    const durationField = durationForm?.elements.namedItem('round_duration_seconds');
    const eventsStatus = root.querySelector('[data-combat-events-status]');
    const eventsList = root.querySelector('[data-combat-events-list]');
    const eventForm = root.querySelector('[data-combat-event-form]');
    const outcomesStatus = root.querySelector('[data-combat-outcomes-status]');
    const outcomesList = root.querySelector('[data-combat-outcomes-list]');
    const outcomeForm = root.querySelector('[data-combat-outcome-form]');
    const currentUser = root.dataset.currentUser || '';

    if (!sessionId || !refresh || !status || !message || !round || !list) return;

    const canManage = root.dataset.canManage === 'true'
        && form instanceof HTMLFormElement && Boolean(fieldset && next && end);
    const listeners = new AbortController();
    const options = { signal: listeners.signal };
    let state = null;
    let disposed = false;
    let busy = false;
    let locked = true;
    let events = [];
    let eventsBusy = false;
    let outcomes = [];
    let outcomesBusy = false;

    initializedRoots.add(root);

    function isActive() {
        return !disposed && root.isConnected;
    }

    const showMessage = messageShower(message);

    function renderEvents() {
        if (!eventsStatus || !eventsList) return;

        const fragment = document.createDocumentFragment();

        events.forEach((event) => {
            const item = document.createElement('li');
            const label = document.createElement('span');

            label.textContent = describeCombatEvent(event);
            item.append(label);

            if (event.status === 'pending') {
                const actions = document.createElement('span');

                if (canManage) {
                    const confirm = document.createElement('button');
                    const decline = document.createElement('button');

                    confirm.type = 'button';
                    confirm.className = 'btn btn-primary';
                    confirm.textContent = 'Подтвердить состав и начать бой';
                    confirm.dataset.combatEventConfirm = event.id;
                    confirm.disabled = busy || locked || eventsBusy;

                    decline.type = 'button';
                    decline.className = 'btn btn-outline-danger';
                    decline.textContent = 'Отклонить';
                    decline.dataset.combatEventDecline = event.id;
                    decline.disabled = busy || locked || eventsBusy;

                    actions.append(confirm, decline);
                }

                if (canManage || (currentUser && event.createdBy === currentUser)) {
                    const cancel = document.createElement('button');

                    cancel.type = 'button';
                    cancel.className = 'btn btn-outline-primary';
                    cancel.textContent = 'Отменить';
                    cancel.dataset.combatEventCancel = event.id;
                    cancel.disabled = busy || locked || eventsBusy;
                    actions.append(cancel);
                }

                if (actions.childElementCount) item.append(actions);
            }

            fragment.append(item);
        });

        eventsList.replaceChildren(fragment);

        if (!events.length) {
            eventsStatus.textContent = 'Событий правил нет.';
            return;
        }

        const pending = events.filter((event) => event.status === 'pending').length;
        eventsStatus.textContent = pending
            ? `События правил: ${events.length}, ждут подтверждения мастера: ${pending}.`
            : `События правил: ${events.length}.`;
    }

    async function loadEvents() {
        if (!isActive() || !eventsStatus || !eventsList) return;

        eventsBusy = true;
        syncControls();

        try {
            const data = await gameStateApi.listCombatEvents(sessionId);

            if (!isActive()) return;

            events = validateCombatEventList(data, sessionId);
            renderEvents();
        } catch (error) {
            if (!isActive()) return;

            events = [];
            renderEvents();
            eventsStatus.textContent = 'Не удалось загрузить события правил.';
            showMessage(error instanceof Error ? error.message : 'Не удалось загрузить события правил.', true);
        } finally {
            eventsBusy = false;

            if (isActive()) syncControls();
        }
    }

    async function writeEvent(action, eventId) {
        if (!isActive() || busy || eventsBusy || locked || !state) return;

        if (!document.querySelector('meta[name="csrf-token"]')?.content) {
            showMessage('Не найден защитный токен. Перезагрузите страницу.', true);
            return;
        }

        eventsBusy = true;
        syncControls();
        showMessage('Сохранение решения по событию правил…');

        try {
            let data;

            if (action === 'confirm') {
                data = await gameStateApi.decideCombatEvent(
                    sessionId, eventId, buildCombatEventDecision({ accepted: true })
                );
            } else if (action === 'decline') {
                data = await gameStateApi.decideCombatEvent(
                    sessionId, eventId, buildCombatEventDecision({ accepted: false })
                );
            } else {
                data = await gameStateApi.cancelCombatEvent(sessionId, eventId);
            }

            if (!isActive()) return;

            if (action === 'cancel') {
                if (data !== null) {
                    throw new Error('Сервер вернул неожиданный ответ отмены события правил.');
                }
            } else if (!data || data.id !== eventId || data.session_id !== sessionId) {
                throw new Error('Сервер не подтвердил решение по событию правил.');
            }

            const successText = action === 'confirm' ? 'Бой начат по событию правил.'
                : action === 'decline' ? 'Событие правил отклонено.'
                    : 'Событие правил отменено.';

            if (action === 'confirm') {
                eventForm?.reset();
                await loadState();
            }

            await loadEvents();
            showMessage(successText);
        } catch (error) {
            if (!isActive()) return;

            showMessage(error instanceof Error ? error.message : 'Не удалось обработать событие правил.', true);
        } finally {
            eventsBusy = false;

            if (isActive()) syncControls();
        }
    }

    function renderOutcomes() {
        if (!outcomesStatus || !outcomesList) return;

        const fragment = document.createDocumentFragment();

        outcomes.forEach((outcome) => {
            const item = document.createElement('li');
            const label = document.createElement('span');

            label.textContent = describeCombatOutcome(outcome);
            item.append(label);

            if (outcome.status === 'pending') {
                const actions = document.createElement('span');

                if (canManage) {
                    const confirm = document.createElement('button');
                    const decline = document.createElement('button');

                    confirm.type = 'button';
                    confirm.className = 'btn btn-primary';
                    confirm.textContent = 'Подтвердить исход и завершить бой';
                    confirm.dataset.combatOutcomeConfirm = outcome.id;
                    confirm.disabled = busy || locked || outcomesBusy;

                    decline.type = 'button';
                    decline.className = 'btn btn-outline-danger';
                    decline.textContent = 'Отклонить';
                    decline.dataset.combatOutcomeDecline = outcome.id;
                    decline.disabled = busy || locked || outcomesBusy;

                    actions.append(confirm, decline);
                }

                if (canManage || (currentUser && outcome.createdBy === currentUser)) {
                    const cancel = document.createElement('button');

                    cancel.type = 'button';
                    cancel.className = 'btn btn-outline-primary';
                    cancel.textContent = 'Отменить';
                    cancel.dataset.combatOutcomeCancel = outcome.id;
                    cancel.disabled = busy || locked || outcomesBusy;
                    actions.append(cancel);
                }

                if (actions.childElementCount) item.append(actions);
            }

            fragment.append(item);
        });

        outcomesList.replaceChildren(fragment);

        if (!outcomes.length) {
            outcomesStatus.textContent = 'Исходов сторон нет.';
            return;
        }

        const pending = outcomes.filter((outcome) => outcome.status === 'pending').length;
        outcomesStatus.textContent = pending
            ? `Исходы сторон: ${outcomes.length}, ждут подтверждения мастера: ${pending}.`
            : `Исходы сторон: ${outcomes.length}.`;
    }

    async function loadOutcomes() {
        if (!isActive() || !outcomesStatus || !outcomesList) return;

        outcomesBusy = true;
        syncControls();

        try {
            const data = await gameStateApi.listCombatOutcomes(sessionId);

            if (!isActive()) return;

            outcomes = validateCombatOutcomeList(data, sessionId);
            renderOutcomes();
        } catch (error) {
            if (!isActive()) return;

            outcomes = [];
            renderOutcomes();
            outcomesStatus.textContent = 'Не удалось загрузить исходы сторон.';
            showMessage(error instanceof Error ? error.message : 'Не удалось загрузить исходы сторон.', true);
        } finally {
            outcomesBusy = false;

            if (isActive()) syncControls();
        }
    }

    async function writeOutcome(action, outcomeId) {
        if (!isActive() || busy || outcomesBusy || locked || !state) return;

        if (!document.querySelector('meta[name="csrf-token"]')?.content) {
            showMessage('Не найден защитный токен. Перезагрузите страницу.', true);
            return;
        }

        outcomesBusy = true;
        syncControls();
        showMessage('Сохранение решения по исходу стороны…');

        try {
            let data;

            if (action === 'confirm') {
                data = await gameStateApi.decideCombatOutcome(
                    sessionId, outcomeId, buildCombatOutcomeDecision({ accepted: true })
                );
            } else if (action === 'decline') {
                data = await gameStateApi.decideCombatOutcome(
                    sessionId, outcomeId, buildCombatOutcomeDecision({ accepted: false })
                );
            } else {
                data = await gameStateApi.cancelCombatOutcome(sessionId, outcomeId);
            }

            if (!isActive()) return;

            if (action === 'cancel') {
                if (data !== null) {
                    throw new Error('Сервер вернул неожиданный ответ отмены исхода стороны.');
                }
            } else if (!data || data.id !== outcomeId || data.session_id !== sessionId) {
                throw new Error('Сервер не подтвердил решение по исходу стороны.');
            }

            const successText = action === 'confirm' ? 'Бой завершён по правилам.'
                : action === 'decline' ? 'Исход стороны отклонён.'
                    : 'Исход стороны отменён.';

            if (action === 'confirm') {
                outcomeForm?.reset();
                await loadState();
            }

            await loadOutcomes();
            showMessage(successText);
        } catch (error) {
            if (!isActive()) return;

            showMessage(error instanceof Error ? error.message : 'Не удалось обработать исход стороны.', true);
        } finally {
            outcomesBusy = false;

            if (isActive()) syncControls();
        }
    }

    function syncControls() {
        root.setAttribute('aria-busy', busy ? 'true' : 'false');
        refresh.disabled = busy;

        const unavailable = busy || locked || !canManage || state === null;

        if (fieldset) {
            fieldset.disabled = unavailable || !state?.session_active || state?.hasTracker;
        }

        if (next) {
            next.disabled = unavailable || !state?.session_active || !state?.combat_active || !state?.turn_order.length;
        }

        if (end) {
            end.disabled = unavailable || !state?.hasTracker;
        }

        if (durationForm) {
            durationForm.hidden = !state?.combat_active;
            durationField.disabled = unavailable || !state?.combat_active;
        }

        if (eventForm) {
            const eventDisabled = unavailable || eventsBusy || !state?.session_active || state?.hasTracker;
            eventForm.querySelectorAll('input, select, textarea, button').forEach((control) => {
                control.disabled = eventDisabled;
            });
        }

        root.querySelectorAll('[data-combat-event-confirm], [data-combat-event-decline], [data-combat-event-cancel]')
            .forEach((control) => {
                control.disabled = busy || locked || eventsBusy || state === null;
            });

        if (outcomeForm) {
            const outcomeDisabled = unavailable || outcomesBusy || !state?.session_active || !state?.combat_active;
            outcomeForm.querySelectorAll('input, select, textarea, button').forEach((control) => {
                control.disabled = outcomeDisabled;
            });
        }

        root.querySelectorAll('[data-combat-outcome-confirm], [data-combat-outcome-decline], [data-combat-outcome-cancel]')
            .forEach((control) => {
                control.disabled = busy || locked || outcomesBusy || state === null;
            });
    }

    function clearState() {
        state = null;
        list.replaceChildren();
        round.hidden = true;
        round.textContent = '';
        status.textContent = 'Актуальное состояние очереди не получено.';
    }

    async function readState() {
        clearState();

        const data = await gameStateApi.getCombatState(sessionId);

        if (!isActive()) return false;

        state = validateCombatState(data, sessionId);
        renderState(status, round, list, state);
        syncDurationField(state);
        locked = false;
        return true;
    }

    function syncDurationField(current) {
        if (!(durationField instanceof HTMLInputElement)) return;

        durationField.value = current?.round_duration_seconds === null || current?.round_duration_seconds === undefined
            ? ''
            : String(current.round_duration_seconds);
    }

    async function loadState() {
        if (!isActive() || busy) return;

        busy = true;
        locked = true;
        syncControls();
        showMessage('Загрузка состояния боя…');

        try {
            if (await readState()) {
                showMessage('Очередь получена с сервера.');
            }
        } catch (error) {
            if (!isActive()) return;

            clearState();
            showMessage(error instanceof Error ? error.message : 'Не удалось загрузить состояние боя.', true);
        } finally {
            busy = false;

            if (isActive()) syncControls();
        }
    }

    async function writeState(action, combatants = null, roundDurationSeconds = null, orderSort = 'manual', initiativeRoll = null) {
        if (!isActive() || busy || locked || !canManage || !state) return;

        if (action === 'start') {
            if (!state.session_active || state.hasTracker) return;
        } else if (action === 'next') {
            if (!state.session_active || !state.combat_active || !state.turn_order.length) return;
        } else if (action === 'end') {
            if (!state.hasTracker) return;
        } else if (action === 'duration') {
            if (!state.combat_active) return;
        } else {
            return;
        }

        if (!document.querySelector('meta[name="csrf-token"]')?.content) {
            showMessage('Не найден защитный токен. Перезагрузите страницу.', true);
            return;
        }

        const successText = action === 'start' ? 'Бой начат.'
            : action === 'next' ? 'Ход переключён.'
                : action === 'duration' ? 'Длительность раунда сохранена.'
                    : 'Очередь боя удалена.';
        let confirmed = false;

        busy = true;
        locked = true;
        syncControls();
        showMessage('Сохранение изменения очереди…');

        try {
            let data;

            if (action === 'start') {
                data = await gameStateApi.startCombat(sessionId, combatants, {
                    roundDurationSeconds,
                    orderSort,
                    rollInitiative: Boolean(initiativeRoll && initiativeRoll.roll),
                    initiativeModifier: initiativeRoll ? initiativeRoll.modifier : null,
                });
            } else if (action === 'next') {
                data = await gameStateApi.nextTurn(sessionId);
            } else if (action === 'duration') {
                data = await gameStateApi.setRoundDuration(sessionId, roundDurationSeconds);
            } else {
                data = await gameStateApi.endCombat(sessionId);
            }

            if (!isActive()) return;

            if (action === 'end') {
                if (data !== null) {
                    throw new Error('Сервер вернул неожиданный ответ завершения боя.');
                }
            } else if (!data || data.session_id !== sessionId || !Array.isArray(data.turn_order)
                || !Number.isInteger(data.current_index) || data.current_index < 0 || data.current_index >= data.turn_order.length
                || !Number.isInteger(data.round_number) || data.round_number < 1) {
                throw new Error('Сервер не подтвердил ожидаемое состояние очереди.');
            }

            confirmed = true;

            if (action === 'start') form.reset();

            if (await readState()) {
                void loadEvents();
                void loadOutcomes();
                showMessage(`${successText} Текущее состояние перечитано.`);
            }
        } catch (error) {
            if (!isActive()) return;

            locked = true;
            clearState();

            const text = error instanceof Error ? error.message : 'Не удалось получить результат операции.';
            const rejected = error instanceof GameStateApiError && REJECTED_STATUSES.has(error.status);

            if (confirmed) {
                showMessage(`${successText} Но перечитать состояние не удалось. ${text} Нажмите «Обновить очередь».`, true);
            } else if (rejected) {
                showMessage(`${text} Перед следующей операцией нажмите «Обновить очередь».`, true);
            } else {
                showMessage(`${text} Операция могла сохраниться. Нажмите «Обновить очередь» и проверьте результат перед повтором.`, true);
            }
        } finally {
            busy = false;

            if (isActive()) syncControls();
        }
    }

    form?.addEventListener('submit', (event) => {
        event.preventDefault();

        if (!isActive() || busy || locked || !canManage || !state?.session_active || state.hasTracker || !form.reportValidity()) return;

        try {
            const combatants = readCombatants(form);
            const seconds = readRoundDuration(form);
            const orderSort = readOrderSort(form);
            const initiativeRoll = readInitiativeRoll(form);
            const prompt = initiativeRoll.roll
                ? 'Начать бой? Сервер бросит инициативу по правилам системы и упорядочит участников по убыванию.'
                : orderSort === 'initiative'
                    ? 'Начать бой? Сервер упорядочит участников по убыванию инициативы.'
                    : 'Начать бой? Порядок ходов будет соответствовать порядку строк, без сортировки по инициативе.';

            if (window.confirm(prompt)) {
                void writeState('start', combatants, seconds, orderSort, initiativeRoll);
            }
        } catch (error) {
            showMessage(error instanceof Error ? error.message : 'Проверьте список участников.', true);
        }
    }, options);

    durationForm?.addEventListener('submit', (event) => {
        event.preventDefault();

        if (!isActive() || busy || locked || !canManage || !state?.combat_active || !durationForm.reportValidity()) return;

        let seconds;

        try {
            seconds = readRoundDuration(durationForm);
        } catch (error) {
            showMessage(error instanceof Error ? error.message : 'Проверьте длительность раунда.', true);
            return;
        }

        void writeState('duration', null, seconds);
    }, options);

    next?.addEventListener('click', () => {
        void writeState('next');
    }, options);

    end?.addEventListener('click', () => {
        if (!isActive() || busy || locked || !canManage || !state?.hasTracker) return;

        if (window.confirm('Завершить бой и удалить очередь? История этой очереди не сохранится.')) {
            void writeState('end');
        }
    }, options);

    refresh.addEventListener('click', () => {
        void loadState();
        void loadEvents();
        void loadOutcomes();
    }, options);

    // Realtime: изменения боя из других вкладок приходят по SSE-потоку
    // игры. Панели перезагружаются так же, как по кнопке «Обновить очередь».
    document.addEventListener('worldloom:combat-changed', (event) => {
        if (!root.isConnected) return;

        const payload = event.detail;
        if (!payload || payload.session_id !== sessionId) return;

        void loadState();
        void loadEvents();
        void loadOutcomes();
    }, options);

    eventForm?.addEventListener('submit', async (event) => {
        event.preventDefault();

        if (!isActive() || busy || eventsBusy || locked || !state?.session_active || state.hasTracker) return;

        if (!document.querySelector('meta[name="csrf-token"]')?.content) {
            showMessage('Не найден защитный токен. Перезагрузите страницу.', true);
            return;
        }

        let payload;

        try {
            const combatantsField = eventForm.elements.namedItem('combatants');
            const combatants = combatantsField instanceof HTMLTextAreaElement && combatantsField.value.trim()
                ? readCombatants(eventForm)
                : null;

            payload = buildCombatEventPayload({
                eventCode: readCombatEventCode(eventForm),
                note: readCombatEventNote(eventForm),
                combatants
            });
        } catch (error) {
            showMessage(error instanceof Error ? error.message : 'Проверьте событие правил.', true);
            return;
        }

        eventsBusy = true;
        syncControls();
        showMessage('Заявление события правил…');

        try {
            const data = await gameStateApi.createCombatEvent(sessionId, payload);

            if (!isActive()) return;

            const created = validateCombatEventList([data], sessionId);

            if (!created.length) {
                throw new Error('Сервер не подтвердил событие правил.');
            }

            eventForm.reset();
            await loadEvents();
            showMessage('Событие правил заявлено и ждёт подтверждения мастера.');
        } catch (error) {
            if (!isActive()) return;

            showMessage(error instanceof Error ? error.message : 'Не удалось заявить событие правил.', true);
        } finally {
            eventsBusy = false;

            if (isActive()) syncControls();
        }
    }, options);

    eventsList?.addEventListener('click', (event) => {
        const target = event.target instanceof Element
            ? event.target.closest('[data-combat-event-confirm], [data-combat-event-decline], [data-combat-event-cancel]')
            : null;

        if (!target) return;

        if (target.dataset.combatEventConfirm) {
            if (window.confirm('Подтвердить состав и начать бой по событию правил?')) {
                void writeEvent('confirm', target.dataset.combatEventConfirm);
            }
        } else if (target.dataset.combatEventDecline) {
            void writeEvent('decline', target.dataset.combatEventDecline);
        } else if (target.dataset.combatEventCancel) {
            void writeEvent('cancel', target.dataset.combatEventCancel);
        }
    }, options);

    outcomeForm?.addEventListener('submit', async (event) => {
        event.preventDefault();

        if (!isActive() || busy || outcomesBusy || locked || !state?.session_active || !state?.combat_active) return;

        if (!document.querySelector('meta[name="csrf-token"]')?.content) {
            showMessage('Не найден защитный токен. Перезагрузите страницу.', true);
            return;
        }

        let payload;

        try {
            payload = buildCombatOutcomePayload({
                sideKey: readCombatOutcomeSideKey(outcomeForm),
                outcomeCode: readCombatOutcomeCode(outcomeForm),
                note: readCombatOutcomeNote(outcomeForm)
            });
        } catch (error) {
            showMessage(error instanceof Error ? error.message : 'Проверьте исход стороны.', true);
            return;
        }

        outcomesBusy = true;
        syncControls();
        showMessage('Заявление исхода стороны…');

        try {
            const data = await gameStateApi.createCombatOutcome(sessionId, payload);

            if (!isActive()) return;

            const created = validateCombatOutcomeList([data], sessionId);

            if (!created.length) {
                throw new Error('Сервер не подтвердил исход стороны.');
            }

            outcomeForm.reset();
            await loadOutcomes();
            showMessage('Исход стороны заявлен и ждёт подтверждения мастера.');
        } catch (error) {
            if (!isActive()) return;

            showMessage(error instanceof Error ? error.message : 'Не удалось заявить исход стороны.', true);
        } finally {
            outcomesBusy = false;

            if (isActive()) syncControls();
        }
    }, options);

    outcomesList?.addEventListener('click', (event) => {
        const target = event.target instanceof Element
            ? event.target.closest('[data-combat-outcome-confirm], [data-combat-outcome-decline], [data-combat-outcome-cancel]')
            : null;

        if (!target) return;

        if (target.dataset.combatOutcomeConfirm) {
            if (window.confirm('Подтвердить исход и завершить бой по правилам?')) {
                void writeOutcome('confirm', target.dataset.combatOutcomeConfirm);
            }
        } else if (target.dataset.combatOutcomeDecline) {
            void writeOutcome('decline', target.dataset.combatOutcomeDecline);
        } else if (target.dataset.combatOutcomeCancel) {
            void writeOutcome('cancel', target.dataset.combatOutcomeCancel);
        }
    }, options);

    root.addEventListener('htmx:beforeCleanupElement', (event) => {
        if (event.detail?.elt !== root || disposed) return;

        disposed = true;
        listeners.abort();
        state = null;
        initializedRoots.delete(root);
    }, options);

    void loadState();
    void loadEvents();
    void loadOutcomes();
}

export function initSessionCombat() {
    document.querySelectorAll('[data-session-combat]').forEach(initPanel);
}
