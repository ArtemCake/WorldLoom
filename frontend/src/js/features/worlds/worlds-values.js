// frontend/src/js/features/worlds/worlds-values.js

// Чистая логика страницы миров: валидация полей карточки и сборка payload
// для JSON-API. Без DOM и сети — всё проверяется в юнит-тестах.

export const WORLD_NAME_MAX_LENGTH = 100;
export const WORLD_SLUG_MAX_LENGTH = 100;
export const WORLD_DESCRIPTION_MAX_LENGTH = 2000;

// Код мира: латиница в нижнем регистре, цифры, дефис и подчёркивание как
// разделитель. Соответствует pattern из WorldCreate/WorldUpdate.
export const WORLD_SLUG_PATTERN = /^[a-z0-9]+(?:[-_][a-z0-9]+)*$/;

export const VISIBILITY_SCOPES = ['private', 'limited', 'public'];

const VISIBILITY_LABELS = {
    private: 'Личная',
    limited: 'Ограниченная',
    public: 'Публичная'
};

function requireText(raw, field, maxLength) {
    const value = String(raw ?? '').trim();

    if (!value) throw new Error(`Укажите ${field}.`);
    if (value.length > maxLength) throw new Error(`${field}: не более ${maxLength} символов.`);

    return value;
}

/** Название мира: обязательное, до 100 символов. */
export function validateWorldName(raw) {
    return requireText(raw, 'название мира', WORLD_NAME_MAX_LENGTH);
}

/** Код мира: обязательный, латиница в нижнем регистре, до 100 символов. */
export function validateWorldSlug(raw) {
    const value = requireText(raw, 'код мира', WORLD_SLUG_MAX_LENGTH);

    if (!WORLD_SLUG_PATTERN.test(value)) {
        throw new Error('Код мира: строчные латинские буквы, цифры, дефис и подчёркивание; без разделителей по краям.');
    }

    return value;
}

/** Описание мира: необязательное, до 2000 символов; пустое превращается в null. */
export function validateWorldDescription(raw) {
    const value = String(raw ?? '').trim();

    if (!value) return null;
    if (value.length > WORLD_DESCRIPTION_MAX_LENGTH) {
        throw new Error(`Описание: не более ${WORLD_DESCRIPTION_MAX_LENGTH} символов.`);
    }

    return value;
}

/** Валидирует видимость: одно из трёх допустимых значений. */
export function validateVisibility(raw) {
    const value = String(raw ?? 'private');

    if (!VISIBILITY_SCOPES.includes(value)) {
        throw new Error('Выберите допустимую видимость мира.');
    }

    return value;
}

/** Подпись видимости для бейджей списка. */
export function visibilityLabel(scope) {
    return VISIBILITY_LABELS[scope] ?? String(scope ?? '');
}

/** Собирает и валидирует общие поля формы создания и правки мира. */
export function validateWorldForm(form) {
    return {
        name: validateWorldName(form.name),
        slug: validateWorldSlug(form.slug),
        description: validateWorldDescription(form.description)
    };
}

/** Payload для POST /worlds. */
export function buildWorldCreatePayload(form, systemId, visibility) {
    return {
        ...validateWorldForm(form),
        system_id: systemId || null,
        visibility_scope: validateVisibility(visibility)
    };
}

/**
 * Payload для PATCH /worlds/{id}. Отправляются только изменённые поля,
 * чтобы не задевать чужие данные и не менять привязку без необходимости.
 */
export function buildWorldUpdatePayload(form, current, systemId, visibility, clearSystem) {
    const next = validateWorldForm(form);
    const payload = {};

    if (next.name !== current.name) payload.name = next.name;
    if (next.slug !== current.slug) payload.slug = next.slug;

    if ((next.description ?? '') !== (current.description ?? '')) {
        payload.description = next.description;
    }

    const nextSystem = clearSystem ? null : (systemId || null);

    if (nextSystem !== current.system_id) {
        if (clearSystem) {
            payload.clear_system = true;
        } else {
            payload.system_id = nextSystem;
        }
    }

    const nextVisibility = validateVisibility(visibility);

    if (nextVisibility !== current.visibility_scope) payload.visibility_scope = nextVisibility;

    return payload;
}