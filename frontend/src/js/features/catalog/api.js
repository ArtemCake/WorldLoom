// frontend/src/js/features/catalog/api.js

import { sessionClient, SessionRefreshError } from '../../shared/http/session-client.js';

const READ_METHODS = new Set(['GET', 'HEAD']);

export class CatalogRequestError extends Error {
    constructor(message, status = 0, uncertain = false) {
        super(message);
        this.name = 'CatalogRequestError';
        this.status = status;
        this.uncertain = uncertain;
    }
}

function errorText(data, status) {
    if (status === 401) return 'Сессия завершена. Войдите в аккаунт снова.';
    if (status === 403) return 'Недостаточно прав для этого действия.';
    if (status === 404) return 'Запись не найдена или уже удалена.';
    if (status === 409) return typeof data?.detail === 'string' ? data.detail : 'Действие конфликтует с текущими данными.';
    if (typeof data?.detail === 'string') return data.detail;

    if (Array.isArray(data?.detail)) {
        const messages = data.detail.map((item) => {
            if (typeof item?.msg !== 'string') return '';

            const path = Array.isArray(item.loc) ? item.loc.filter((part) => part !== 'body').join('.') : '';
            return path ? `${path}: ${item.msg}` : item.msg;
        }).filter(Boolean);

        if (messages.length) return messages.join('; ');
    }

    return `Не удалось выполнить запрос (${status}).`;
}

/**
 * Запрос к JSON-API каталога.
 *
 * Отличается от клиента игровых систем тем, что спокойно принимает ответ 204
 * без тела (удаление записи) и не считает его неожиданным форматом.
 */
export async function requestCatalog(path, method = 'GET', payload, { readOnly = false } = {}) {
    const verb = String(method).toUpperCase();
    const mutation = !READ_METHODS.has(verb) && !readOnly;
    const headers = new Headers({ Accept: 'application/json' });

    if (payload !== undefined) headers.set('Content-Type', 'application/json');

    if (!READ_METHODS.has(verb) && !document.querySelector('meta[name="csrf-token"]')?.content) {
        throw new CatalogRequestError('Не найден защитный токен страницы. Обновите страницу.', 403);
    }

    let response;

    try {
        response = await sessionClient.sessionFetch(path, {
            method: verb,
            headers,
            body: payload === undefined ? undefined : JSON.stringify(payload),
            retryAfterRefresh: !mutation
        });
    } catch (error) {
        if (error instanceof SessionRefreshError) {
            throw new CatalogRequestError(error.message, error.status);
        }

        const message = mutation
            ? 'Ответ сервера не получен. Изменение могло сохраниться — проверьте данные перед повтором.'
            : 'Не удалось связаться с сервером. Повторите загрузку.';

        throw new CatalogRequestError(message, 0, mutation);
    }

    let data = null;
    const contentType = response.headers.get('Content-Type') || '';

    if (/(?:application\/json|application\/[^;]+\+json)(?:;|$)/i.test(contentType)) {
        try {
            data = await response.json();
        } catch {
            if (response.ok) {
                throw new CatalogRequestError('Не удалось прочитать ответ сервера. Обновите данные.', 0, mutation);
            }
        }
    }

    if (!response.ok) {
        throw new CatalogRequestError(errorText(data, response.status), response.status, mutation && response.status >= 500);
    }

    return data;
}
