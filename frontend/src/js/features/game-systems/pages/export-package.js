// frontend/src/js/features/game-systems/pages/export-package.js

// Выгрузка JSON-пакета игровой системы (GET /game-systems/items/{id}/export).
// Модуль разделён на чистые части (имя файла, сохранение blob'а) и сетевую,
// чтобы его можно было проверить без браузера.

import { sessionClient, SessionRefreshError } from '../../../shared/http/session-client.js';

export class ExportRequestError extends Error {
    constructor(message, status = 0) {
        super(message);
        this.name = 'ExportRequestError';
        this.status = status;
    }
}

export function exportFilename(disposition, systemId) {
    const match = /filename="([^"]*)"/i.exec(String(disposition ?? ''));
    const name = (match?.[1] ?? '').trim();

    return name.length > 0 ? name : `${systemId}-export.json`;
}

export async function requestExportPackage(systemId) {
    if (typeof systemId !== 'string' || !systemId) {
        throw new TypeError('Не указан идентификатор игровой системы.');
    }

    const path = `/game-systems/items/${encodeURIComponent(systemId)}/export`;
    let response;

    try {
        response = await sessionClient.sessionFetch(path, { method: 'GET', retryAfterRefresh: true });
    } catch (error) {
        if (error instanceof SessionRefreshError) {
            throw new ExportRequestError(error.message, error.status);
        }

        throw new ExportRequestError('Не удалось связаться с сервером. Повторите попытку.', 0);
    }

    if (!response.ok) {
        let detail = '';

        try {
            const data = await response.json();
            detail = typeof data?.detail === 'string' ? data.detail : '';
        } catch {
            detail = '';
        }

        const message = response.status === 401
            ? 'Сессия завершена. Войдите в аккаунт снова.'
            : response.status === 403
                ? 'Недостаточно прав для экспорта системы.'
                : detail || `Не удалось выгрузить пакет (${response.status}).`;

        throw new ExportRequestError(message, response.status);
    }

    return {
        blob: await response.blob(),
        filename: exportFilename(response.headers.get('Content-Disposition'), systemId)
    };
}

export function saveBlob(blob, filename, {
    doc = document,
    createUrl = (value) => URL.createObjectURL(value),
    revokeUrl = (value) => URL.revokeObjectURL(value)
} = {}) {
    const url = createUrl(blob);
    const anchor = doc.createElement('a');

    anchor.href = url;
    anchor.download = filename;
    doc.body.append(anchor);
    anchor.click();
    anchor.remove();
    revokeUrl(url);
}