// frontend/src/js/features/catalog/shared.js

import { element } from '../../shared/dom/elements.js';

const TRANSLIT = {
    а: 'a', б: 'b', в: 'v', г: 'g', д: 'd', е: 'e', ё: 'e', ж: 'zh', з: 'z',
    и: 'i', й: 'y', к: 'k', л: 'l', м: 'm', н: 'n', о: 'o', п: 'p', р: 'r',
    с: 's', т: 't', у: 'u', ф: 'f', х: 'h', ц: 'ts', ч: 'ch', ш: 'sh', щ: 'sch',
    ъ: '', ы: 'y', ь: '', э: 'e', ю: 'yu', я: 'ya'
};

/** Превратить название в допустимый slug (латиница, цифры, дефисы). */
export function slugify(text) {
    return String(text ?? '')
        .toLowerCase()
        .split('')
        .map((char) => TRANSLIT[char] ?? char)
        .join('')
        .replace(/[^a-z0-9]+/g, '-')
        .replace(/^-+|-+$/g, '')
        .slice(0, 100);
}

export function badge(text, modifier = '') {
    const node = element('span', text, 'catalog__badge');

    if (modifier) node.classList.add(`catalog__badge--${modifier}`);

    return node;
}

export function visibilityBadge(scope) {
    return scope === 'public' ? badge('Публичная', 'public') : badge('Личная', 'private');
}

export function fillSystemSelect(select, systems, selectedId) {
    select.replaceChildren();

    if (!systems.length) {
        select.append(element('option', 'Нет доступных систем'));
        select.disabled = true;
        return '';
    }

    select.disabled = false;

    for (const system of systems) {
        const option = element('option', system.name || system.slug || 'Без названия');

        option.value = system.id;
        select.append(option);
    }

    const target = systems.some((system) => system.id === selectedId) ? selectedId : systems[0].id;

    select.value = target;
    return target;
}

export function formatDate(value) {
    if (!value) return '';

    const date = new Date(value);

    return Number.isNaN(date.getTime()) ? '' : date.toLocaleDateString('ru-RU');
}

/** Ограниченный набор «человеческих» фактов карточки по виду справочника. */
export function itemFacts(kind, item) {
    const facts = [];

    const push = (label, value) => {
        if (value === null || value === undefined || value === '' || value === false) return;
        facts.push([label, String(value)]);
    };

    switch (kind) {
        case 'races':
            push('Скорость', item.speed);
            break;
        case 'classes':
            push('Кость хитов', item.hit_die ? `d${item.hit_die}` : '');
            push('Заклинания', item.spellcasting_ability);
            break;
        case 'subclasses':
            push('Уровень', item.level_unlock);
            break;
        case 'spells':
            push('Уровень', item.level === 0 ? 'Заговор' : item.level);
            push('Время', item.casting_time);
            push('Дистанция', item.range);
            push('Длительность', item.duration);
            break;
        case 'magic-schools':
            push('Цвет', item.color_theme);
            if (item.is_forbidden_in_setting) push('Статус', 'Запрещена в мире');
            break;
        case 'abilities':
            push('Активация', item.activation_type);
            push('В день', item.uses_per_day);
            break;
        case 'effects':
            push('Тип', item.effect_type);
            push('Длительность', item.duration_type);
            break;
        case 'equipment':
            push('Вес', item.weight === null || item.weight === undefined ? '' : `${item.weight} фнт`);
            break;
        case 'languages':
            push('Письменность', item.script);
            if (item.is_secret) push('Доступ', 'Тайный');
            break;
        case 'creatures':
            push('КБ', item.armor_class);
            push('Хиты', item.hit_points);
            push('Опасность', item.challenge_rating);
            break;
        default:
            break;
    }

    return facts;
}
