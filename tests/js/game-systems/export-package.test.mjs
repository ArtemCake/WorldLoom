// tests/js/game-systems/export-package.test.mjs

import assert from 'node:assert/strict';
import test from 'node:test';

import {
    ExportRequestError,
    exportFilename,
    requestExportPackage,
    saveBlob
} from '../../../frontend/src/js/features/game-systems/pages/export-package.js';
import { sessionClient, SessionRefreshError } from '../../../frontend/src/js/shared/http/session-client.js';

const SYSTEM_ID = '11111111-1111-4111-8111-111111111111';

function withFetchStub(response, run) {
    const original = sessionClient.sessionFetch;
    sessionClient.sessionFetch = response;

    return run().finally(() => {
        sessionClient.sessionFetch = original;
    });
}

function okResponse({ disposition = `attachment; filename="${SYSTEM_ID}-export.json"` } = {}) {
    return {
        ok: true,
        status: 200,
        headers: { get: (name) => (name === 'Content-Disposition' ? disposition : null) },
        blob: async () => ({ kind: 'blob' })
    };
}

function errorResponse(status, detail) {
    return {
        ok: false,
        status,
        headers: { get: () => null },
        json: async () => ({ detail })
    };
}

// ── Имя файла ─────────────────────────────────────────────────────────

test('exportFilename читает имя из Content-Disposition', () => {
    assert.equal(exportFilename('attachment; filename="dnd-5e-export.json"', SYSTEM_ID), 'dnd-5e-export.json');
});

test('exportFilename откатывается к идентификатору системы', () => {
    assert.equal(exportFilename(null, SYSTEM_ID), `${SYSTEM_ID}-export.json`);
    assert.equal(exportFilename('attachment', SYSTEM_ID), `${SYSTEM_ID}-export.json`);
    assert.equal(exportFilename('attachment; filename=""', SYSTEM_ID), `${SYSTEM_ID}-export.json`);
    assert.equal(exportFilename('attachment; filename="   "', SYSTEM_ID), `${SYSTEM_ID}-export.json`);
});

// ── Запрос пакета ─────────────────────────────────────────────────────

test('requestExportPackage возвращает пакет и имя файла', async () => {
    const calls = [];
    const stub = async (path, options) => {
        calls.push({ path, options });
        return okResponse({ disposition: 'attachment; filename="system-export.json"' });
    };

    const result = await withFetchStub(stub, () => requestExportPackage(SYSTEM_ID));

    assert.equal(calls.length, 1);
    assert.equal(calls[0].path, `/game-systems/items/${SYSTEM_ID}/export`);
    assert.equal(calls[0].options.method, 'GET');
    assert.equal(calls[0].options.retryAfterRefresh, true);
    assert.deepEqual(result.blob, { kind: 'blob' });
    assert.equal(result.filename, 'system-export.json');
});

test('requestExportPackage требует идентификатор системы', async () => {
    await assert.rejects(() => requestExportPackage(''), TypeError);
    await assert.rejects(() => requestExportPackage(null), TypeError);
});

test('requestExportPackage сообщает об отказе прав', async () => {
    await withFetchStub(async () => errorResponse(403, 'нет прав'), async () => {
        await assert.rejects(
            () => requestExportPackage(SYSTEM_ID),
            (error) => {
                assert.ok(error instanceof ExportRequestError);
                assert.equal(error.status, 403);
                assert.equal(error.message, 'Недостаточно прав для экспорта системы.');
                return true;
            }
        );
    });
});

test('requestExportPackage сообщает об истёкшей сессии', async () => {
    await withFetchStub(async () => errorResponse(401, 'нужен вход'), async () => {
        await assert.rejects(
            () => requestExportPackage(SYSTEM_ID),
            (error) => {
                assert.equal(error.status, 401);
                assert.equal(error.message, 'Сессия завершена. Войдите в аккаунт снова.');
                return true;
            }
        );
    });
});

test('requestExportPackage использует detail сервера для прочих отказов', async () => {
    await withFetchStub(async () => errorResponse(500, 'Пакет недоступен'), async () => {
        await assert.rejects(
            () => requestExportPackage(SYSTEM_ID),
            (error) => {
                assert.equal(error.status, 500);
                assert.equal(error.message, 'Пакет недоступен');
                return true;
            }
        );
    });
});

test('requestExportPackage переводит сбой обновления сессии', async () => {
    const failure = new SessionRefreshError(401, 'Сессия закрыта');

    await withFetchStub(async () => {
        throw failure;
    }, async () => {
        await assert.rejects(
            () => requestExportPackage(SYSTEM_ID),
            (error) => {
                assert.ok(error instanceof ExportRequestError);
                assert.equal(error.status, 401);
                assert.equal(error.message, 'Сессия закрыта');
                return true;
            }
        );
    });
});

test('requestExportPackage сообщает о связи с сервером', async () => {
    await withFetchStub(async () => {
        throw new TypeError('Failed to fetch');
    }, async () => {
        await assert.rejects(
            () => requestExportPackage(SYSTEM_ID),
            (error) => {
                assert.equal(error.status, 0);
                assert.equal(error.message, 'Не удалось связаться с сервером. Повторите попытку.');
                return true;
            }
        );
    });
});

// ── Сохранение файла ──────────────────────────────────────────────────

test('saveBlob создаёт ссылку скачивания и освобождает URL', () => {
    const clicks = [];
    const appended = [];
    const revoked = [];
    const anchor = {
        href: '',
        download: '',
        click() {
            clicks.push(this);
        },
        remove() {
            this.removed = true;
        }
    };
    const doc = {
        createElement: (tag) => {
            assert.equal(tag, 'a');
            return anchor;
        },
        body: {
            append: (element) => appended.push(element)
        }
    };

    saveBlob({ kind: 'blob' }, 'package.json', {
        doc,
        createUrl: () => 'blob:mock-url',
        revokeUrl: (url) => revoked.push(url)
    });

    assert.equal(anchor.href, 'blob:mock-url');
    assert.equal(anchor.download, 'package.json');
    assert.deepEqual(appended, [anchor]);
    assert.deepEqual(clicks, [anchor]);
    assert.equal(anchor.removed, true);
    assert.deepEqual(revoked, ['blob:mock-url']);
});