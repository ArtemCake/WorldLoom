// frontend/src/js/features/games/world-filter.js

/** Явная подсказка интерфейса при отказе 409 о несовместимом мире (ТЗ §5). */
export const INCOMPATIBLE_WORLD_HINT = 'Измените игровую систему или снимите привязку мира.';

/** Значение поля мира для отправки: пустой выбор — снятие привязки (null). */
export function normalizeWorldId(value) {
    const text = String(value ?? '').trim();

    return text || null;
}

/** Подсказка для отказа 409 о несовместимом мире; для прочих — пустая строка. */
export function worldFilterHint(error) {
    if (error?.status !== 409) return '';

    const message = typeof error?.message === 'string' ? error.message : '';

    return message.includes('игровой системе') ? INCOMPATIBLE_WORLD_HINT : '';
}