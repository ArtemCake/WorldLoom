// tests/js/media/media-values.test.mjs

// Чистая логика страницы медиатеки: форматирование размеров и дат,
// проверка выбираемого файла, право удаления и подписи заданий AI-генерации.

import test from 'node:test';
import assert from 'node:assert/strict';

import {
    AI_PROMPT_MAX_LENGTH,
    aiJobErrorText,
    aiJobProgressText,
    aiJobStatusLabel,
    canDeleteAsset,
    formatDateTime,
    formatDimensions,
    formatFileSize,
    validateUploadFile
} from '../../../frontend/src/js/features/media/media-values.js';

test('formatFileSize переводит байты в Б, КБ и МБ', () => {
    assert.equal(formatFileSize(0), '0 Б');
    assert.equal(formatFileSize(512), '512 Б');
    assert.equal(formatFileSize(1024), '1 КБ');
    assert.equal(formatFileSize(1536), '2 КБ');
    assert.equal(formatFileSize(1048576), '1.0 МБ');
    assert.equal(formatFileSize(1572864), '1.5 МБ');
});

test('formatFileSize возвращает пустую строку для некорректных значений', () => {
    assert.equal(formatFileSize(null), '');
    assert.equal(formatFileSize(-5), '');
    assert.equal(formatFileSize('abc'), '');
    assert.equal(formatFileSize(undefined), '');
});

test('formatDateTime форматирует корректную дату и отвергает мусор', () => {
    const text = formatDateTime('2026-12-28T10:30:00Z');

    assert.ok(text.length > 0);
    assert.ok(text.includes(':'));
    assert.equal(formatDateTime(''), '');
    assert.equal(formatDateTime(null), '');
    assert.equal(formatDateTime('not-a-date'), '');
});

test('formatDimensions собирает стороны изображения', () => {
    assert.equal(formatDimensions(1920, 1080), '1920×1080');
    assert.equal(formatDimensions(0, 100), '');
    assert.equal(formatDimensions(null, null), '');
    assert.equal(formatDimensions(-1, 5), '');
});

test('validateUploadFile принимает изображение допустимого размера', () => {
    const file = { type: 'image/png', size: 1024 };

    assert.equal(validateUploadFile(file, 2048), file);
});

test('validateUploadFile отклоняет отсутствующий, пустой и слишком большой файл', () => {
    assert.throws(() => validateUploadFile(null, 2048), /Выберите файл/);
    assert.throws(() => validateUploadFile({ type: 'image/png', size: 0 }, 2048), /пустой/);
    assert.throws(
        () => validateUploadFile({ type: 'image/png', size: 4096 }, 2048),
        /превышает допустимый размер/
    );
});

test('validateUploadFile отклоняет чужой тип и не ограничивает без лимита', () => {
    assert.throws(
        () => validateUploadFile({ type: 'application/pdf', size: 10 }, 2048),
        /JPEG, PNG, WebP и GIF/
    );

    // Пустой тип — сервер проверит байты; клиентский лимит 0 отключён.
    const file = { type: '', size: 10 ** 9 };

    assert.equal(validateUploadFile(file, 0), file);
});

test('canDeleteAsset разрешает удаление только владельцу ассета', () => {
    const asset = { uploader_id: 'user-1' };

    assert.equal(canDeleteAsset(asset, 'user-1'), true);
    assert.equal(canDeleteAsset(asset, 'user-2'), false);
    assert.equal(canDeleteAsset(asset, ''), false);
    assert.equal(canDeleteAsset(null, 'user-1'), false);
});

test('aiJobStatusLabel переводит статусы в русские подписи', () => {
    assert.equal(aiJobStatusLabel('queued'), 'В очереди');
    assert.equal(aiJobStatusLabel('RUNNING'), 'Выполняется');
    assert.equal(aiJobStatusLabel('completed'), 'Завершено');
    assert.equal(aiJobStatusLabel('failed'), 'Ошибка');
    assert.equal(aiJobStatusLabel('cancelled'), 'Отменено');
    assert.equal(aiJobStatusLabel('unknown-status'), 'unknown-status');
    assert.equal(aiJobStatusLabel(''), '');
    assert.equal(aiJobStatusLabel(null), '');
});

test('aiJobProgressText показывает прогресс и ограничивает стопроцентным значением', () => {
    assert.equal(aiJobProgressText({ progress_percent: 45 }), '45%');
    assert.equal(aiJobProgressText({ progress_percent: 150 }), '100%');
    assert.equal(aiJobProgressText({ progress_percent: null }), '');
    assert.equal(aiJobProgressText({}), '');
    assert.equal(aiJobProgressText(null), '');
});

test('aiJobErrorText отдаёт лог ошибки или дежурную фразу', () => {
    assert.equal(aiJobErrorText({ error_log: '  сбой модели  ' }), 'сбой модели');
    assert.equal(aiJobErrorText({}), 'Задание завершилось без описания ошибки.');
    assert.equal(aiJobErrorText(null), 'Задание завершилось без описания ошибки.');
});

test('AI_PROMPT_MAX_LENGTH совпадает с лимитом шаблона', () => {
    assert.equal(AI_PROMPT_MAX_LENGTH, 2000);
});