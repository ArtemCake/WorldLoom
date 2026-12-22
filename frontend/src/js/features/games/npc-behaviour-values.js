// frontend/src/js/features/games/npc-behaviour-values.js

/**
 * Значения панели поведения НПС: разбор маршрута, сборка отправки и
 * человекочитаемый вывод решений и восприятия.
 *
 * Модуль не обращается к DOM и к сети: только проверки и преобразования,
 * поэтому его можно покрыть тестами без браузера.
 */

const MODES = new Set(['manual', 'automatic']);
const PROFILES = new Set(['idle', 'guard', 'patrol', 'follow']);
const STATUSES = new Set(['active', 'target_lost', 'waiting_master']);
const ACTIONS = new Set([
    'idle', 'alert', 'hold_position', 'patrol_next', 'follow',
    'search_last_known', 'wait_master'
]);

export const MAX_PERCEPTION_RADIUS = 60;
export const MAX_HEARING_RADIUS = 60;
export const MAX_ROUTE_POINTS = 100;
export const MAX_KNOWLEDGE_TEXT = 2000;
export const MAX_COORDINATE = 1_000_000;

export const NPC_MODE_LABELS = Object.freeze({
    manual: 'Ручной',
    automatic: 'Автоматический'
});

export const NPC_PROFILE_LABELS = Object.freeze({
    idle: 'Без действия',
    guard: 'Охрана позиции',
    patrol: 'Патрулирование',
    follow: 'Следование за целью'
});

export const NPC_STATUS_LABELS = Object.freeze({
    active: 'Действует',
    target_lost: 'Цель потеряна',
    waiting_master: 'Ждёт мастера'
});

export const NPC_SENSE_LABELS = Object.freeze({
    sight: 'видит',
    hearing: 'слышит'
});

const SENSE_LABELS = NPC_SENSE_LABELS;

const ACTION_LABELS = Object.freeze({
    idle: 'Без действия',
    alert: 'Тревога: замечен нарушитель',
    hold_position: 'Держит позицию',
    patrol_next: 'Шаг по маршруту',
    follow: 'Следует за целью',
    search_last_known: 'Ищет цель на последнем известном месте',
    wait_master: 'Ждёт решения мастера'
});

const REASON_LABELS = Object.freeze({
    manual_mode: 'режим «Ручной»',
    no_perception: 'нет восприятия',
    not_placed: 'НПС не размещён токеном на сцене',
    no_grid: 'у сцены нет сетки гексов',
    outside_grid: 'токен НПС вне сетки',
    intruder_perceived: 'замечен чужой токен',
    intruder_heard: 'услышан шум чужого токена',
    no_intruders: 'чужих токенов не замечено',
    target_heard: 'цель не видна, но слышна',
    route_active: 'маршрут не пройден',
    route_complete: 'маршрут пройден',
    target_perceived: 'цель на месте',
    target_not_perceived: 'цель не замечена',
    fallback_no_target: 'нет цели',
    fallback_no_route: 'маршрут не задан',
    idle_profile: 'профиль «Без действия»'
});

function isIdentifier(value) {
    return typeof value === 'string' && value.trim() !== '';
}

export function parseRoute(text) {
    const source = String(text ?? '').trim();

    if (!source) return [];

    const chunks = source.split(/[;\n]+/).map((item) => item.trim()).filter(Boolean);

    if (chunks.length > MAX_ROUTE_POINTS) {
        throw new Error(`В маршруте не больше ${MAX_ROUTE_POINTS} точек.`);
    }

    const points = chunks.map((chunk) => {
        const match = /^(-?\d+)\s*,\s*(-?\d+)$/.exec(chunk);

        if (!match) {
            throw new Error(`Точка «${chunk}» должна быть парой чисел «x,y».`);
        }

        const grid_x = Number(match[1]);
        const grid_y = Number(match[2]);

        for (const [name, value] of [['x', grid_x], ['y', grid_y]]) {
            if (!Number.isSafeInteger(value) || Math.abs(value) > MAX_COORDINATE) {
                throw new Error(`Координата ${name} точки «${chunk}» вне допустимого диапазона.`);
            }
        }

        return { grid_x, grid_y };
    });

    const seen = new Set();

    for (const point of points) {
        const key = `${point.grid_x},${point.grid_y}`;

        if (seen.has(key)) {
            throw new Error(`В маршруте повторяются точки: ${key}.`);
        }

        seen.add(key);
    }

    return points;
}

export function formatRoute(route) {
    if (!Array.isArray(route)) return '';

    return route
        .filter((point) => point && Number.isSafeInteger(point.grid_x) && Number.isSafeInteger(point.grid_y))
        .map((point) => `${point.grid_x},${point.grid_y}`)
        .join('; ');
}

function readInteger(values, name, { min, max, label }) {
    const raw = String(values.get(name) ?? '').trim();

    if (!raw) {
        throw new Error(`Укажите значение: ${label}.`);
    }

    const value = Number(raw);

    if (!Number.isSafeInteger(value) || value < min || value > max) {
        throw new Error(`${label} должно быть целым числом от ${min} до ${max}.`);
    }

    return value;
}

function readChoice(values, name, allowed, label) {
    const value = String(values.get(name) ?? '');

    if (!allowed.has(value)) {
        throw new Error(`Выберите допустимое значение: ${label}.`);
    }

    return value;
}

/**
 * Тело запроса. Отправляются все управляемые поля: сервер не сбрасывает
 * непереданные поля, но полный набор проще проверить на клиенте.
 *
 * `values` — заполненная `FormData` формы настройки. При создании настройки
 * `clear_target` не передаётся: схема создания его не принимает.
 */
export function buildPayload(values, { sceneId, create = false } = {}) {
    const route = parseRoute(values.get('route'));
    const target = String(values.get('target_token_id') ?? '').trim();
    const cleared = values.has('clear_target');
    const payload = {
        mode: readChoice(values, 'mode', MODES, 'режим поведения'),
        profile: readChoice(values, 'profile', PROFILES, 'профиль поведения'),
        perception_radius: readInteger(values, 'perception_radius', {
            min: 0, max: MAX_PERCEPTION_RADIUS, label: 'Радиус восприятия'
        }),
        hearing_radius: readInteger(values, 'hearing_radius', {
            min: 0, max: MAX_HEARING_RADIUS, label: 'Радиус слуха'
        }),
        route
    };

    if (cleared && target) {
        throw new Error('Нельзя одновременно задать цель и снять её.');
    }

    if (isIdentifier(sceneId)) {
        payload.scene_id = sceneId;
    }

    if (cleared) {
        if (!create) payload.clear_target = true;
    } else if (target) {
        payload.target_token_id = target;
    }

    return payload;
}

export function validateBehaviour(data, gameId) {
    if (!data || typeof data !== 'object') {
        throw new Error('Сервер вернул пустую настройку поведения.');
    }

    if (data.game_id !== gameId) {
        throw new Error('Сервер вернул настройку другой игры.');
    }

    if (!isIdentifier(data.id) || !isIdentifier(data.npc_id)
        || !MODES.has(data.mode) || !PROFILES.has(data.profile) || !STATUSES.has(data.status)) {
        throw new Error('Сервер вернул настройку поведения в неподдерживаемом виде.');
    }

    if (!Number.isSafeInteger(data.perception_radius)
        || data.perception_radius < 0 || data.perception_radius > MAX_PERCEPTION_RADIUS) {
        throw new Error('Сервер вернул недопустимый радиус восприятия.');
    }

    if (!Number.isSafeInteger(data.hearing_radius)
        || data.hearing_radius < 0 || data.hearing_radius > MAX_HEARING_RADIUS) {
        data.hearing_radius = 0;
    }

    return data;
}

/**
 * Тело запроса знания мастера: позиция цели или заметка.
 * Позиция требует токен, заметка — текст; смешивать нельзя.
 */
export function buildKnowledgePayload({ kind, targetTokenId = '', text = '' }) {
    if (kind === 'target_position') {
        if (!isIdentifier(targetTokenId)) {
            throw new Error('Выберите токен, чью позицию сообщает мастер.');
        }

        return { kind, target_token_id: targetTokenId };
    }

    const note = String(text ?? '').trim();

    if (!note) {
        throw new Error('Текст заметки обязателен.');
    }

    if (note.length > MAX_KNOWLEDGE_TEXT) {
        throw new Error(`Заметка длиннее ${MAX_KNOWLEDGE_TEXT} символов.`);
    }

    return { kind: 'note', text: note };
}

export function validatePerception(data) {
    if (!data || typeof data !== 'object' || typeof data.available !== 'boolean') {
        throw new Error('Сервер вернул снимок восприятия в неподдерживаемом виде.');
    }

    if (!Array.isArray(data.tokens)) {
        data.tokens = [];
    }

    return data;
}

export function validateStep(data) {
    if (!data || typeof data !== 'object' || !STATUSES.has(data.status)
        || !data.decision || typeof data.decision !== 'object') {
        throw new Error('Сервер вернул шаг автоматики в неподдерживаемом виде.');
    }

    validatePerception(data.perception);

    if (data.messages === undefined) {
        data.messages = [];
    }

    if (!Array.isArray(data.messages) || data.messages.some((item) => typeof item !== 'string')) {
        throw new Error('Сервер вернул сообщения мастера в неподдерживаемом виде.');
    }

    return data;
}

export function describeDecision(decision) {
    if (!decision || typeof decision !== 'object') return 'Решение не получено.';

    const action = ACTION_LABELS[decision.action] ?? `Действие «${decision.action ?? '—'}»`;
    const reason = REASON_LABELS[decision.reason] ?? decision.reason;

    if (!reason) return action;

    return `${action} (${reason}).`;
}

export function describePerception(perception) {
    if (!perception || typeof perception !== 'object') return 'Снимок восприятия не получен.';

    if (!perception.available) {
        const reason = REASON_LABELS[perception.reason] ?? perception.reason ?? 'причина не указана';

        return `Восприятие недоступно: ${reason}.`;
    }

    const tokens = Array.isArray(perception.tokens) ? perception.tokens : [];

    if (!tokens.length) {
        return `Восприятие доступно: в радиусе ${perception.radius} гексов ничего не замечено.`;
    }

    const names = tokens.map((token) => {
        const name = typeof token.display_name === 'string' && token.display_name.trim()
            ? token.display_name.trim()
            : 'Токен без названия';
        const sense = SENSE_LABELS[token.sense] ?? SENSE_LABELS.sight;

        return `${name} (${token.grid_x},${token.grid_y}) — ${token.distance} гекс., ${sense}.`;
    });

    return `Восприятие доступно: замечено ${tokens.length}. ${names.join(' ')}`;
}

export function describeMessages(messages) {
    if (!Array.isArray(messages) || messages.length === 0) return '';

    return `Сообщения мастера: ${messages.join(' ')}`;
}

export function describeStatus(status) {
    return NPC_STATUS_LABELS[status] ?? status ?? '—';
}