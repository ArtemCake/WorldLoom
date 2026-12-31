// frontend/src/js/features/game-systems/pages/element-locks.js

// Управление сессионными блокировками элементов черновика системы (ПР-07).
// Блокировка удерживает элемент за редактором между транзакциями: у блокировки
// есть владелец и срок удержания. Блокировка освобождается владельцем либо
// истекает по сроку, после чего элемент может занять другой редактор.

import { requestGameSystem } from '../api/game-system-api.js';

const initializedRoots = new WeakSet();

const ELEMENTS = ['mechanic', 'text'];
const ELEMENT_LABELS = {
    mechanic: 'Механика',
    text: 'Текст'
};

export function initElementLocks() {
    const root = document.querySelector('[data-game-systems-page]');

    if (!root || initializedRoots.has(root)) return;

    const locksContainer = root.querySelector('[data-book-locks]');
    const systemId = root.dataset.systemId;
    const mode = root.dataset.pageMode;

    if (!locksContainer || !systemId || mode !== 'edit') {
        return;
    }

    initializedRoots.add(root);

    const controller = new AbortController();
    const { signal } = controller;

    let busy = false;
    let locks = { mechanic: null, text: null };

    function setStatusText(element, text) {
        const status = locksContainer.querySelector(`[data-lock-status="${element}"]`);
        if (status) status.textContent = text;
    }

    function updateButtonVisibility(element) {
        const acquire = locksContainer.querySelector(`[data-lock-acquire="${element}"]`);
        const release = locksContainer.querySelector(`[data-lock-release="${element}"]`);
        const lock = locks[element];

        if (!acquire || !release) return;

        if (lock) {
            // Блокировка существует: показать «Освободить», скрыть «Захватить».
            acquire.hidden = true;
            release.hidden = false;
        } else {
            // Блокировки нет: показать «Захватить», скрыть «Освободить».
            acquire.hidden = false;
            release.hidden = true;
        }
    }

    async function loadLockState() {
        if (busy) return;

        busy = true;
        locksContainer.setAttribute('aria-busy', 'true');

        try {
            for (const element of ELEMENTS) {
                try {
                    const lock = await requestGameSystem(`/game-systems/items/${encodeURIComponent(systemId)}/locks/${element}`);
                    locks[element] = lock;
                    updateButtonVisibility(element);

                    if (lock) {
                        const expires = new Date(lock.expires_at);
                        setStatusText(element, `до ${expires.toLocaleTimeString('ru-RU')}`);
                    } else {
                        setStatusText(element, 'свободно');
                    }
                } catch (error) {
                    // 404 означает, что блокировки нет — это нормально.
                    if (error?.status === 404) {
                        locks[element] = null;
                        updateButtonVisibility(element);
                        setStatusText(element, 'свободно');
                    } else {
                        setStatusText(element, 'ошибка загрузки');
                    }
                }
            }
        } finally {
            busy = false;
            locksContainer.setAttribute('aria-busy', 'false');
        }
    }

    async function acquireLock(element) {
        if (busy) return;

        busy = true;
        locksContainer.setAttribute('aria-busy', 'true');
        setStatusText(element, 'захват…');

        try {
            const lock = await requestGameSystem(
                `/game-systems/items/${encodeURIComponent(systemId)}/locks/${element}`,
                'POST',
                {}
            );

            locks[element] = lock;
            updateButtonVisibility(element);

            const expires = new Date(lock.expires_at);
            setStatusText(element, `до ${expires.toLocaleTimeString('ru-RU')}`);
        } catch (error) {
            const message = error instanceof Error ? error.message : 'Не удалось захватить блокировку.';
            setStatusText(element, message);
        } finally {
            busy = false;
            locksContainer.setAttribute('aria-busy', 'false');
        }
    }

    async function releaseLock(element) {
        if (busy) return;

        busy = true;
        locksContainer.setAttribute('aria-busy', 'true');
        setStatusText(element, 'освобождение…');

        try {
            await requestGameSystem(
                `/game-systems/items/${encodeURIComponent(systemId)}/locks/${element}`,
                'DELETE'
            );

            locks[element] = null;
            updateButtonVisibility(element);
            setStatusText(element, 'свободно');
        } catch (error) {
            const message = error instanceof Error ? error.message : 'Не удалось освободить блокировку.';
            setStatusText(element, message);
        } finally {
            busy = false;
            locksContainer.setAttribute('aria-busy', 'false');
        }
    }

    // Обработчики кнопок.
    locksContainer.addEventListener('click', (event) => {
        const acquireButton = event.target.closest('[data-lock-acquire]');
        if (acquireButton) {
            const element = acquireButton.dataset.lockAcquire;
            if (element) acquireLock(element);
            return;
        }

        const releaseButton = event.target.closest('[data-lock-release]');
        if (releaseButton) {
            const element = releaseButton.dataset.lockRelease;
            if (element) releaseLock(element);
        }
    }, { signal });

    // Показать контейнер блокировок и загрузить состояние.
    locksContainer.hidden = false;
    loadLockState();

    // Повторная загрузка при обновлении страницы.
    document.addEventListener('htmx:beforeCleanupElement', (event) => {
        if (event.detail?.elt !== root && !event.detail?.elt?.contains(root)) return;
        controller.abort();
    }, { signal });

    // Периодическое обновление состояния блокировок (каждые 30 секунд).
    const interval = setInterval(loadLockState, 30000);

    document.addEventListener('htmx:beforeCleanupElement', () => {
        clearInterval(interval);
    }, { signal });
}