// frontend/src/js/features/worlds/my-worlds-page.js

// Страница «Миры»: список миров с фильтрами по системе и поиском, создание,
// правка карточки и снятие с публикации. Данные приходят из JSON-API через
// requestCatalog; список систем — из /game-systems.

import { requestCatalog } from '../catalog/api.js';
import { slugify } from '../catalog/shared.js';
import { element } from '../../shared/dom/elements.js';
import { showNotice } from '../../shared/ui/notifications.js';
import {
    buildWorldCreatePayload,
    buildWorldUpdatePayload,
    visibilityLabel
} from './worlds-values.js';

const initializedRoots = new WeakSet();
const PAGE_SIZE = 50;

export function initWorldsPage() {
    for (const root of document.querySelectorAll('[data-worlds-page]')) {
        mountWorldsPage(root);
    }
}

function mountWorldsPage(root) {
    if (initializedRoots.has(root)) return;

    const currentUser = root.dataset.currentUser || '';

    const message = root.querySelector('[data-worlds-message]');
    const login = root.querySelector('[data-worlds-login]');
    const content = root.querySelector('[data-worlds-content]');
    const createForm = root.querySelector('[data-world-create-form]');
    const nameInput = root.querySelector('[data-world-name]');
    const slugInput = root.querySelector('[data-world-slug]');
    const descriptionInput = root.querySelector('[data-world-description]');
    const systemSelect = root.querySelector('[data-world-system]');
    const visibilitySelect = root.querySelector('[data-world-visibility]');
    const createButton = root.querySelector('[data-world-create]');
    const filterSystemSelect = root.querySelector('[data-world-filter-system]');
    const searchInput = root.querySelector('[data-world-search]');
    const unassignedBox = root.querySelector('[data-world-unassigned]');
    const filterRun = root.querySelector('[data-world-filter-run]');
    const filterReset = root.querySelector('[data-world-filter-reset]');
    const list = root.querySelector('[data-world-list]');
    const moreButton = root.querySelector('[data-world-more]');
    const card = root.querySelector('[data-world-card]');
    const cardTitle = root.querySelector('[data-world-title]');
    const closeButton = root.querySelector('[data-world-close]');
    const editForm = root.querySelector('[data-world-edit-form]');
    const editName = root.querySelector('[data-world-edit-name]');
    const editSlug = root.querySelector('[data-world-edit-slug]');
    const editDescription = root.querySelector('[data-world-edit-description]');
    const editSystem = root.querySelector('[data-world-edit-system]');
    const editVisibility = root.querySelector('[data-world-edit-visibility]');
    const editHint = root.querySelector('[data-world-edit-hint]');
    const editSave = root.querySelector('[data-world-edit-save]');
    const deactivateButton = root.querySelector('[data-world-deactivate]');

    if (!message || !login || !content || !createForm || !nameInput || !slugInput || !descriptionInput
        || !systemSelect || !visibilitySelect || !createButton || !filterSystemSelect || !searchInput
        || !unassignedBox || !filterRun || !filterReset || !list || !moreButton || !card || !cardTitle
        || !closeButton || !editForm || !editName || !editSlug || !editDescription || !editSystem
        || !editVisibility || !editHint || !editSave || !deactivateButton) return;

    initializedRoots.add(root);

    const { signal } = new AbortController();

    let systems = [];
    let worlds = [];
    let nextOffset = null;
    let selected = null;
    let busy = false;

    function setMessage(text, isError = false) {
        message.textContent = text;
        message.classList.toggle('catalog__message--error', isError);
    }

    function showLogin() {
        login.hidden = false;
        content.hidden = true;
    }

    function fail(error) {
        const text = error instanceof Error ? error.message : 'Не удалось выполнить действие.';

        setMessage(text, true);
        showNotice(text, 'error');

        if (error?.status === 401) showLogin();
    }

    function actionButton(label, className, handler) {
        const node = element('button', label, className);

        node.type = 'button';
        node.addEventListener('click', handler, { signal });

        return node;
    }

    function empty(container, text) {
        container.replaceChildren(element('li', text, 'catalog__empty'));
    }

    function badge(text, modifier = '') {
        const node = element('span', text, 'catalog__badge');

        if (modifier) node.classList.add(`catalog__badge--${modifier}`);

        return node;
    }

    function systemName(systemId) {
        if (!systemId) return 'Без системы';

        const system = systems.find((item) => item.id === systemId);

        return system ? (system.name || system.slug || 'Система') : 'Система';
    }

    // Select системы для формы: «Без системы» + список систем.
    function fillFormSystemSelect(select, selectedId) {
        select.replaceChildren();

        const none = element('option', 'Без системы');

        none.value = '';
        select.append(none);

        for (const system of systems) {
            const option = element('option', system.name || system.slug || 'Без названия');

            option.value = system.id;
            select.append(option);
        }

        select.value = systems.some((item) => item.id === selectedId) ? selectedId : '';

        return select.value;
    }

    // Select системы для фильтра: «Все системы» + список систем.
    function fillFilterSystemSelect() {
        filterSystemSelect.replaceChildren();

        const all = element('option', 'Все системы');

        all.value = '';
        filterSystemSelect.append(all);

        for (const system of systems) {
            const option = element('option', system.name || system.slug || 'Без названия');

            option.value = system.id;
            filterSystemSelect.append(option);
        }

        filterSystemSelect.value = '';
    }

    function buildWorldQuery() {
        const params = new URLSearchParams();

        params.set('limit', String(PAGE_SIZE));

        if (unassignedBox.checked) {
            params.set('unassigned', 'true');
        } else if (filterSystemSelect.value) {
            params.set('system_id', filterSystemSelect.value);
        }

        const query = searchInput.value.trim();

        if (query) params.set('search', query);

        return params.toString();
    }

    function renderList() {
        list.replaceChildren();

        if (!worlds.length) {
            empty(list, 'Миров не найдено. Создайте первый мир.');
            moreButton.hidden = true;
            return;
        }

        for (const world of worlds) {
            const row = element('li', '', 'catalog__person');
            const identity = element('div', '', 'catalog__person-identity');

            identity.append(element('span', world.name, 'catalog__person-name'));
            identity.append(badge(visibilityLabel(world.visibility_scope), world.visibility_scope === 'public' ? 'public' : 'private'));
            identity.append(badge(systemName(world.system_id)));

            row.append(identity);

            const actions = element('div', '', 'catalog__person-actions');

            actions.append(actionButton('Открыть', 'btn btn-primary btn-sm', () => openWorld(world)));
            row.append(actions);
            list.append(row);
        }

        moreButton.hidden = nextOffset === null;
    }

    async function loadWorlds(offset = 0, append = false) {
        if (busy) return;

        busy = true;
        setMessage('Загрузка…');

        try {
            const params = new URLSearchParams(buildWorldQuery());

            params.set('offset', String(offset));

            const data = await requestCatalog(`/worlds?${params.toString()}`);
            const page = Array.isArray(data) ? data : [];

            worlds = append ? worlds.concat(page) : page;
            nextOffset = page.length === PAGE_SIZE ? offset + page.length : null;
            renderList();
            content.hidden = false;
            setMessage('Данные обновлены.');
        } catch (error) {
            fail(error);
        } finally {
            busy = false;
        }
    }

    async function loadPage() {
        if (busy) return;

        busy = true;
        setMessage('Загрузка…');

        try {
            const [systemList] = await Promise.all([
                requestCatalog('/game-systems'),
                loadWorldsSilently()
            ]);

            systems = Array.isArray(systemList) ? systemList : [];
            fillFormSystemSelect(systemSelect, null);
            fillFilterSystemSelect();
            fillFormSystemSelect(editSystem, null);
            content.hidden = false;
            setMessage('Данные обновлены.');
        } catch (error) {
            fail(error);
        } finally {
            busy = false;
        }
    }

    // Загрузка списка миров без setMessage, чтобы loadPage не перезаписывал статус.
    async function loadWorldsSilently() {
        try {
            const params = new URLSearchParams(buildWorldQuery());

            params.set('offset', '0');

            const data = await requestCatalog(`/worlds?${params.toString()}`);

            worlds = Array.isArray(data) ? data : [];
            nextOffset = worlds.length === PAGE_SIZE ? worlds.length : null;
            renderList();
        } catch (error) {
            fail(error);
        }
    }

    function findWorld(worldId) {
        return worlds.find((item) => item.id === worldId) ?? null;
    }

    function openWorld(world) {
        selected = {
            id: world.id,
            name: world.name,
            slug: world.slug,
            description: world.description ?? '',
            system_id: world.system_id ?? null,
            visibility_scope: world.visibility_scope
        };

        cardTitle.textContent = world.name;
        editName.value = world.name;
        editSlug.value = world.slug;
        editDescription.value = world.description ?? '';
        fillFormSystemSelect(editSystem, world.system_id);
        editVisibility.value = world.visibility_scope;
        editHint.textContent = 'Смена системы или снятие привязки недоступны, если мир уже используют игры.';
        card.hidden = false;
        card.scrollIntoView({ behavior: 'smooth', block: 'start' });
        setMessage(`Мир «${world.name}» открыт.`);
    }

    function closeCard() {
        selected = null;
        card.hidden = true;
    }

    async function submitCreate() {
        const payload = buildWorldCreatePayload(
            { name: nameInput.value, slug: slugInput.value, description: descriptionInput.value },
            systemSelect.value,
            visibilitySelect.value
        );

        await requestCatalog('/worlds', 'POST', payload);

        nameInput.value = '';
        slugInput.value = '';
        descriptionInput.value = '';
        showNotice('Мир создан', 'success');
        await loadWorldsSilently();
    }

    async function submitUpdate() {
        if (!selected) return;

        const clearSystem = !editSystem.value && Boolean(selected.system_id);
        const payload = buildWorldUpdatePayload(
            { name: editName.value, slug: editSlug.value, description: editDescription.value },
            selected,
            editSystem.value,
            editVisibility.value,
            clearSystem
        );

        if (!Object.keys(payload).length) {
            setMessage('Изменений нет.');
            return;
        }

        const updated = await requestCatalog(`/worlds/${encodeURIComponent(selected.id)}`, 'PATCH', payload);

        const summary = findWorld(selected.id);

        if (summary) {
            summary.name = updated.name;
            summary.slug = updated.slug;
            summary.description = updated.description;
            summary.system_id = updated.system_id;
            summary.visibility_scope = updated.visibility_scope;
        }

        selected = {
            id: updated.id,
            name: updated.name,
            slug: updated.slug,
            description: updated.description ?? '',
            system_id: updated.system_id ?? null,
            visibility_scope: updated.visibility_scope
        };

        cardTitle.textContent = updated.name;
        renderList();
        setMessage('Мир сохранён.');
        showNotice('Мир сохранён', 'success');
    }

    async function deactivateWorld() {
        if (!selected) return;

        if (!window.confirm(`Снять мир «${selected.name}» с публикации? Новые игры не смогут выбрать этот мир.`)) return;

        try {
            await requestCatalog(`/worlds/${encodeURIComponent(selected.id)}`, 'DELETE');

            worlds = worlds.filter((item) => item.id !== selected.id);
            closeCard();
            renderList();
            setMessage('Мир снят с публикации.');
            showNotice('Мир снят с публикации', 'success');
        } catch (error) {
            fail(error);
        }
    }

    // Автогенерация кода мира из названия, пока код не изменён вручную.
    nameInput.addEventListener('input', () => {
        if (!slugInput.value || slugInput.dataset.autofilled === 'true') {
            const next = slugify(nameInput.value);

            slugInput.value = next;
            slugInput.dataset.autofilled = next ? 'true' : 'false';
        }
    }, { signal });

    slugInput.addEventListener('input', () => {
        slugInput.dataset.autofilled = 'false';
    }, { signal });

    createForm.addEventListener('submit', async (event) => {
        event.preventDefault();

        try {
            await submitCreate();
        } catch (error) {
            fail(error);
        }
    }, { signal });

    editForm.addEventListener('submit', async (event) => {
        event.preventDefault();

        try {
            await submitUpdate();
        } catch (error) {
            fail(error);
        }
    }, { signal });

    filterRun.addEventListener('click', () => loadWorlds(0), { signal });
    filterReset.addEventListener('click', () => {
        filterSystemSelect.value = '';
        searchInput.value = '';
        unassignedBox.checked = false;
        loadWorlds(0);
    }, { signal });
    searchInput.addEventListener('keydown', (event) => {
        if (event.key === 'Enter') {
            event.preventDefault();
            loadWorlds(0);
        }
    }, { signal });

    moreButton.addEventListener('click', () => {
        if (nextOffset !== null) loadWorlds(nextOffset, true);
    }, { signal });

    closeButton.addEventListener('click', closeCard, { signal });
    deactivateButton.addEventListener('click', deactivateWorld, { signal });

    if (!currentUser) {
        setMessage('Войдите, чтобы управлять мирами.');
        showLogin();
        return;
    }

    loadPage();
}