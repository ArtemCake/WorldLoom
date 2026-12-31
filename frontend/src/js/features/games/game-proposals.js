// frontend/src/js/features/games/game-proposals.js

import { requestGameJson } from './game-http.js';

const initializedRoots = new WeakSet();

export function initGameProposals() {
    const root = document.querySelector('[data-game-proposals]');

    if (!root || initializedRoots.has(root)) return;

    const gameId = root.dataset.gameId;
    const isMaster = root.dataset.isMaster === 'true';
    const currentUser = root.dataset.currentUser;
    const message = root.querySelector('[data-proposals-message]');
    const createForm = root.querySelector('[data-proposal-create-form]');
    const sheetSelect = root.querySelector('[data-proposal-sheet-select]');
    const attributesContainer = root.querySelector('[data-proposal-attributes]');
    const attributesHint = root.querySelector('[data-proposal-attributes-hint]');
    const attributesList = root.querySelector('[data-proposal-attributes-list]');
    const createButton = root.querySelector('[data-proposal-create-button]');
    const createError = root.querySelector('[data-proposal-create-error]');

    if (!gameId) return;

    initializedRoots.add(root);

    const controller = new AbortController();
    const { signal } = controller;

    function setMessage(text, isError = false) {
        if (!message) return;
        message.textContent = text;
        message.classList.toggle('lobby-page__message--error', isError);
    }

    function setCreateError(text) {
        if (!createError) return;
        createError.textContent = text || '';
    }

    async function loadSheetState(sheetId) {
        if (!sheetId || !attributesList) return;

        attributesHint.textContent = 'Загрузка состояния листа…';
        attributesList.replaceChildren();
        createButton.disabled = true;

        try {
            const state = await requestGameJson(`/characters/sheets/${encodeURIComponent(sheetId)}/state`);
            const attributes = state?.state?.attributes || {};
            const codes = Object.keys(attributes).sort();

            if (codes.length === 0) {
                attributesHint.textContent = 'У листа нет числовых показателей.';
                return;
            }

            attributesHint.textContent = `Текущая ревизия: ${state.revision}. Измените нужные значения:`;

            const list = document.createElement('div');
            list.className = 'proposal-attributes';

            for (const code of codes) {
                const label = document.createElement('label');
                label.className = 'lobby-field';

                const span = document.createElement('span');
                span.textContent = code;

                const input = document.createElement('input');
                input.type = 'number';
                input.name = `attr_${code}`;
                input.value = String(attributes[code]);
                input.min = '-999999';
                input.max = '999999';
                input.dataset.attributeCode = code;
                input.dataset.originalValue = String(attributes[code]);

                label.append(span, input);
                list.append(label);
            }

            attributesList.replaceChildren(list);
            attributesContainer.hidden = false;
            createButton.disabled = false;
        } catch (error) {
            attributesHint.textContent = error instanceof Error ? error.message : 'Не удалось загрузить состояние листа.';
            createButton.disabled = true;
        }
    }

    async function submitCreate(event) {
        event.preventDefault();
        setCreateError('');

        if (!createForm || !sheetSelect) return;

        const sheetId = sheetSelect.value;
        if (!sheetId) {
            setCreateError('Выберите лист персонажа.');
            return;
        }

        if (!document.querySelector('meta[name="csrf-token"]')?.content) {
            setCreateError('Не найден защитный токен. Обновите страницу.');
            return;
        }

        const messageInput = createForm.querySelector('[name="message"]');
        const messageText = messageInput?.value?.trim() || null;

        // Собрать изменения атрибутов.
        const changes = {};
        const inputs = attributesList?.querySelectorAll('input[data-attribute-code]') || [];

        for (const input of inputs) {
            const code = input.dataset.attributeCode;
            const original = input.dataset.originalValue;
            const current = input.value;

            // Отправляем только изменённые значения.
            if (current !== original && current !== '') {
                changes[code] = Number(current);
            }
        }

        if (Object.keys(changes).length === 0) {
            setCreateError('Измените хотя бы один показатель.');
            return;
        }

        const payload = {
            changes: { attributes: changes },
            message: messageText
        };

        createButton.disabled = true;
        setMessage('Отправка предложения…');

        try {
            await requestGameJson(`/games/${encodeURIComponent(gameId)}/sheets/${encodeURIComponent(sheetId)}/proposals`, {
                method: 'POST',
                body: payload
            });

            setMessage('Предложение отправлено. Обновите страницу, чтобы увидеть его в списке.');
            createForm.reset();
            attributesContainer.hidden = true;
            attributesList.replaceChildren();
            createButton.disabled = true;
        } catch (error) {
            setCreateError(error instanceof Error ? error.message : 'Не удалось отправить предложение.');
        } finally {
            createButton.disabled = false;
        }
    }

    async function cancelProposal(proposalId) {
        if (!window.confirm('Отозвать это предложение?')) return;

        setMessage('Отзыв предложения…');

        try {
            await requestGameJson(`/games/${encodeURIComponent(gameId)}/proposals/${encodeURIComponent(proposalId)}/cancel`, {
                method: 'POST'
            });

            setMessage('Предложение отозвано. Обновите страницу.');
        } catch (error) {
            setMessage(error instanceof Error ? error.message : 'Не удалось отозвать предложение.', true);
        }
    }

    async function decideProposal(form) {
        const proposalId = form.dataset.proposalId;
        if (!proposalId) return;

        if (!document.querySelector('meta[name="csrf-token"]')?.content) {
            setMessage('Не найден защитный токен. Обновите страницу.', true);
            return;
        }

        const checkboxes = form.querySelectorAll('input[data-decision-item]:checked');
        const accepted = Array.from(checkboxes).map((input) => input.value);

        const payload = { accepted_attributes: accepted };

        setMessage('Отправка решения…');

        try {
            await requestGameJson(`/games/${encodeURIComponent(gameId)}/proposals/${encodeURIComponent(proposalId)}/decision`, {
                method: 'POST',
                body: payload
            });

            setMessage('Решение отправлено. Обновите страницу, чтобы увидеть обновлённый список.');
        } catch (error) {
            setMessage(error instanceof Error ? error.message : 'Не удалось отправить решение.', true);
        }
    }

    // Обработчики формы создания.
    if (createForm && sheetSelect) {
        sheetSelect.addEventListener('change', () => {
            const sheetId = sheetSelect.value;
            if (sheetId) {
                loadSheetState(sheetId);
            } else {
                attributesContainer.hidden = true;
                attributesList.replaceChildren();
                createButton.disabled = true;
            }
        }, { signal });

        createForm.addEventListener('submit', submitCreate, { signal });
    }

    // Обработчики кнопок отмены и решения.
    root.addEventListener('click', (event) => {
        const cancelButton = event.target.closest('[data-proposal-cancel]');
        if (cancelButton) {
            const proposalId = cancelButton.dataset.proposalId;
            if (proposalId) {
                cancelProposal(proposalId);
            }
            return;
        }

        const decideForm = event.target.closest('[data-proposal-decision-form]');
        if (decideForm && event.target.matches('[data-proposal-decide-button]')) {
            event.preventDefault();
            decideProposal(decideForm);
        }
    }, { signal });

    document.addEventListener('htmx:beforeCleanupElement', (event) => {
        if (event.detail?.elt !== root && !event.detail?.elt?.contains(root)) return;
        controller.abort();
    }, { signal });

    setMessage('');
}