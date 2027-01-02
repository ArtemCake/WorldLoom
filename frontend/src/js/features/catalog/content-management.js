// frontend/src/js/features/catalog/content-management.js

// Форма импорта заклинаний с dnd.su: система выбирается на сервере
// (только свои активные системы), ссылки вводятся списком.

import { sessionClient } from '../../shared/http/session-client.js';

const initializedRoots = new WeakSet();

function collectUrls(raw) {
    return raw
        .split('\n')
        .map((line) => line.trim())
        .filter(Boolean);
}

export function initDndImport() {
    const root = document.querySelector('[data-dnd-import]');
    if (!root || initializedRoots.has(root)) return;
    initializedRoots.add(root);

    const form = root.querySelector('[data-import-form]');
    const status = root.querySelector('[data-import-status]');
    if (!form || !status) return;

    form.addEventListener('submit', async (event) => {
        event.preventDefault();

        const systemId = form.querySelector('[data-import-system]')?.value;
        const urls = collectUrls(form.querySelector('[data-import-urls]')?.value || '');

        if (!systemId || urls.length === 0) {
            status.textContent = 'Выберите систему и укажите хотя бы одну ссылку.';
            status.className = 'catalog__message catalog__message--error';
            return;
        }

        status.textContent = 'Импорт…';
        status.className = 'catalog__message';

        try {
            const response = await sessionClient.sessionFetch(`/game-systems/${systemId}/import/dnd-su`, {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify({ spell_urls: urls }),
                retryAfterRefresh: false
            });

            const data = await response.json().catch(() => null);

            if (!response.ok || !data || !Array.isArray(data.imported)) {
                throw new Error(data?.detail || `Сервер вернул статус ${response.status}.`);
            }

            const parts = [`Импортировано: ${data.imported.length}`];
            if (data.skipped.length) parts.push(`Пропущено: ${data.skipped.length}`);
            if (data.failed.length) parts.push(`Ошибок: ${data.failed.length}`);

            status.textContent = parts.join(' · ');
            status.className = 'catalog__message';
        } catch (error) {
            status.textContent = error instanceof Error ? error.message : 'Импорт не выполнен.';
            status.className = 'catalog__message catalog__message--error';
        }
    });
}