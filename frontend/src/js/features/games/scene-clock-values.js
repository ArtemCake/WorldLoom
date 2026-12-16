// frontend/src/js/features/games/scene-clock-values.js

/**
 * Шкала игрового времени сцены (ТЗ §6.4, ПР-17).
 *
 * Время сцен независимо: правка одной шкалы не касается других сцен.
 * Вне боя шкала двигается на длительность действия; во время боя идёт
 * раундами очереди, поэтому продвижение по длительности отклоняется.
 */

//: Предел хранения шкалы: 100000 суток в секундах.
export const MAX_SCENE_CLOCK_SECONDS = 8_640_000_000;

//: Предел одного продвижения: сутки игрового времени.
export const MAX_SCENE_CLOCK_ADVANCE_SECONDS = 86_400;

export function formatClock(seconds) {
    if (!Number.isInteger(seconds) || seconds < 0) {
        throw new Error('Шкала сцены должна быть неотрицательным целым числом секунд.');
    }

    if (seconds === 0) {
        return '0 с';
    }

    const days = Math.floor(seconds / 86_400);
    const hours = Math.floor((seconds % 86_400) / 3_600);
    const minutes = Math.floor((seconds % 3_600) / 60);
    const rest = seconds % 60;
    const parts = [];

    if (days) parts.push(`${days} сут`);
    if (hours) parts.push(`${hours} ч`);
    if (minutes) parts.push(`${minutes} мин`);
    if (rest) parts.push(`${rest} с`);

    return parts.join(' ');
}

function readInteger(field, label) {
    const raw = typeof field === 'string' ? field.trim() : '';

    if (!raw) {
        throw new Error(`Укажите ${label}.`);
    }

    const value = Number(raw);

    if (!Number.isInteger(value)) {
        throw new Error(`${label} задаётся целым числом.`);
    }

    return value;
}

export function buildAdvancePayload({ seconds, reason }) {
    const preparedSeconds = readInteger(seconds, 'длительность');

    if (preparedSeconds < 1 || preparedSeconds > MAX_SCENE_CLOCK_ADVANCE_SECONDS) {
        throw new Error(`Длительность действия — от 1 до ${MAX_SCENE_CLOCK_ADVANCE_SECONDS} секунд.`);
    }

    const preparedReason = typeof reason === 'string' ? reason.trim() : '';

    if (preparedReason.length > 200) {
        throw new Error('Причина не длиннее 200 символов.');
    }

    return { seconds: preparedSeconds, reason: preparedReason || null };
}

export function buildSetPayload({ elapsedSeconds, reason }) {
    const preparedSeconds = readInteger(elapsedSeconds, 'значение шкалы');

    if (preparedSeconds < 0 || preparedSeconds > MAX_SCENE_CLOCK_SECONDS) {
        throw new Error(`Шкала сцены — от 0 до ${MAX_SCENE_CLOCK_SECONDS} секунд.`);
    }

    const preparedReason = typeof reason === 'string' ? reason.trim() : '';

    if (preparedReason.length > 200) {
        throw new Error('Причина не длиннее 200 символов.');
    }

    return { elapsed_seconds: preparedSeconds, reason: preparedReason || null };
}

export function validateClock(data, sceneId) {
    if (!data || typeof data !== 'object' || Array.isArray(data)) {
        throw new Error('Сервер вернул неподдерживаемую шкалу сцены.');
    }

    if (data.scene_id !== sceneId) {
        throw new Error('Сервер вернул шкалу другой сцены.');
    }

    if (!Number.isInteger(data.elapsed_seconds) || data.elapsed_seconds < 0
        || data.elapsed_seconds > MAX_SCENE_CLOCK_SECONDS) {
        throw new Error('Сервер вернул некорректное значение шкалы сцены.');
    }

    if (data.last_reason !== null && data.last_reason !== undefined && typeof data.last_reason !== 'string') {
        throw new Error('Сервер вернул некорректную причину изменения шкалы.');
    }

    return {
        sceneId: data.scene_id,
        elapsedSeconds: data.elapsed_seconds,
        lastReason: typeof data.last_reason === 'string' ? data.last_reason : null
    };
}
