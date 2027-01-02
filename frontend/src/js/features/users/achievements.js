// frontend/src/js/features/users/achievements.js

import { sessionClient } from '../../shared/http/session-client.js';

const initializedRoots = new WeakSet();

function element(tag, className, text) {
    const node = document.createElement(tag);
    if (className) node.className = className;
    if (text != null) node.textContent = text;
    return node;
}

function renderAchievement(item) {
    const row = element('div', 'profile-achievement' + (item.is_completed ? ' profile-achievement--completed' : ''));

    const head = element('div', 'profile-achievement__head');
    head.append(element('span', 'profile-achievement__title', item.title));

    if (item.is_completed) {
        head.append(element('span', 'profile-achievement__badge', 'Получено'));
    } else {
        head.append(element('span', 'profile-achievement__progress', `${item.progress} / ${item.target}`));
    }

    row.append(head);
    row.append(element('p', 'profile-achievement__description', item.description));

    if (!item.is_completed && item.target > 0) {
        const bar = element('div', 'profile-achievement__bar');
        const fill = element('div', 'profile-achievement__bar-fill');
        const ratio = Math.min(1, item.progress / item.target);
        fill.style.width = `${Math.round(ratio * 100)}%`;
        bar.append(fill);
        row.append(bar);
    }

    return row;
}

function renderList(container, data) {
    container.replaceChildren();

    const reputation = element('p', 'profile-achievements__reputation');
    reputation.append(element('strong', null, String(data.reputation ?? 0)));
    reputation.append(document.createTextNode(' очков репутации'));
    container.append(reputation);

    const list = element('div', 'profile-achievements__list');

    for (const item of data.achievements ?? []) {
        list.append(renderAchievement(item));
    }

    container.append(list);
}

async function loadAchievements(container) {
    try {
        const response = await sessionClient.sessionFetch('/profile/achievements', {
            method: 'GET',
            headers: { Accept: 'application/json' },
            retryAfterRefresh: false
        });

        if (!response.ok) throw new Error(`status ${response.status}`);

        const data = await response.json();
        if (!data || typeof data !== 'object' || !Array.isArray(data.achievements)) throw new Error('bad payload');

        renderList(container, data);
    } catch {
        container.replaceChildren(element('p', 'profile-achievements__error', 'Не удалось загрузить достижения.'));
    }
}

export function initAchievements() {
    const container = document.querySelector('[data-achievements]');
    if (!container || initializedRoots.has(container)) return;
    initializedRoots.add(container);

    void loadAchievements(container);
}