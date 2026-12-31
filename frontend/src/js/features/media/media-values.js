// frontend/src/js/features/media/media-values.js

// Чистая логика страницы медиатеки: форматирование размеров и дат,
// проверка выбираемого файла и подписи заданий AI-генерации.
// Без DOM и сети — всё проверяется в юнит-тестах.

export const AI_PROMPT_MAX_LENGTH = 2000;

const IMAGE_TYPES = new Set(['image/jpeg', 'image/png', 'image/webp', 'image/gif']);

// Статусы заданий генерации и их русские подписи. Сервер может прислать
// любое строковое значение, поэтому неизвестный статус показывается как есть.
const AI_JOB_STATUS_LABELS = {
    queued: 'В очереди',
    pending: 'В очереди',
    running: 'Выполняется',
    processing: 'Выполняется',
    completed: 'Завершено',
    succeeded: 'Завершено',
    failed: 'Ошибка',
    error: 'Ошибка',
    cancelled: 'Отменено'
};

/** Человекочитаемый размер файла: Б, КБ или МБ. */
export function formatFileSize(bytes) {
    if (bytes === null || bytes === undefined || bytes === '') return '';

    const value = Number(bytes);

    if (!Number.isFinite(value) || value < 0) return '';
    if (value < 1024) return `${value} Б`;

    const kilobytes = value / 1024;

    if (kilobytes < 1024) return `${Math.round(kilobytes)} КБ`;

    return `${(value / 1048576).toFixed(1)} МБ`;
}

/** Дата и время создания в ru-RU; пустая строка для некорректных значений. */
export function formatDateTime(value) {
    if (!value) return '';

    const date = new Date(value);

    if (Number.isNaN(date.getTime())) return '';

    return date.toLocaleString('ru-RU', {
        day: '2-digit',
        month: '2-digit',
        year: 'numeric',
        hour: '2-digit',
        minute: '2-digit'
    });
}

/** Подпись размеров изображения: «1920×1080» или пустая строка. */
export function formatDimensions(width, height) {
    if (!Number.isInteger(width) || !Number.isInteger(height) || width <= 0 || height <= 0) return '';

    return `${width}×${height}`;
}

/**
 * Проверка выбираемого файла перед загрузкой.
 *
 * Сервер всё равно проверяет реальные байты (Pillow), поэтому клиентская
 * проверка — только ранняя подсказка: тип изображения и лимит размера.
 */
export function validateUploadFile(file, maxBytes) {
    if (!file) throw new Error('Выберите файл изображения.');

    if (file.type && !IMAGE_TYPES.has(file.type)) {
        throw new Error('Поддерживаются изображения JPEG, PNG, WebP и GIF.');
    }

    if (!(file.size > 0)) throw new Error('Выбран пустой файл.');

    const limit = Number(maxBytes);

    if (Number.isFinite(limit) && limit > 0 && file.size > limit) {
        throw new Error(`Файл превышает допустимый размер (${Math.round(limit / 1048576)} МБ).`);
    }

    return file;
}

/** Удалить ассет может только тот, кто его загрузил. */
export function canDeleteAsset(asset, currentUserId) {
    if (!asset || !currentUserId) return false;

    return asset.uploader_id === currentUserId;
}

/** Русская подпись статуса задания AI-генерации. */
export function aiJobStatusLabel(status) {
    const key = String(status ?? '').toLowerCase();

    return AI_JOB_STATUS_LABELS[key] ?? (status ? String(status) : '');
}

/** Прогресс задания: «45%» или пустая строка, если прогресс не задан. */
export function aiJobProgressText(job) {
    const raw = job?.progress_percent;

    if (raw === null || raw === undefined || raw === '') return '';

    const value = Number(raw);

    if (!Number.isFinite(value) || value < 0) return '';

    return `${Math.min(100, Math.round(value))}%`;
}

/** Текст ошибки задания: сам лог или дежурная фраза. */
export function aiJobErrorText(job) {
    const log = String(job?.error_log ?? '').trim();

    return log || 'Задание завершилось без описания ошибки.';
}