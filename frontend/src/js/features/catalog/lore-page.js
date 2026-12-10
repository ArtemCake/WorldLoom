// frontend/src/js/features/catalog/lore-page.js

import { requestCatalog } from './api.js';
import { element } from '../../shared/dom/elements.js';
import { showNotice } from '../../shared/ui/notifications.js';
import { fillSystemSelect, slugify, visibilityBadge } from './shared.js';

const initializedRoots = new WeakSet();

const TYPE_LABELS = {
    location: 'Место',
    event: 'Событие',
    organization: 'Организация',
    person: 'Персонаж',
    legend: 'Легенда',
    other: 'Другое'
};

export function initCatalogLore() {
    for (const root of document.querySelectorAll('[data-catalog-lore]')) {
        mountLore(root);
    }
}

function mountLore(root) {
    if (initializedRoots.has(root)) return;

    const currentUser = root.dataset.currentUser || '';

    const message = root.querySelector('[data-catalog-message]');
    const login = root.querySelector('[data-catalog-login]');
    const list = root.querySelector('[data-catalog-list]');
    const systemSelect = root.querySelector('[data-catalog-system]');
    const search = root.querySelector('[data-catalog-search]');
    const createButton = root.querySelector('[data-lore-create]');
    const reloadButton = root.querySelector('[data-catalog-reload]');
    const form = root.querySelector('[data-lore-form]');

    if (!message || !login || !list || !systemSelect || !search || !reloadButton || !form) return;

    initializedRoots.add(root);

    const { signal } = new AbortController();

    const formTitle = form.querySelector('[data-lore-form-title]');
    const titleInput = form.querySelector('[data-lore-title]');
    const slugInput = form.querySelector('[data-lore-slug]');
    const typeSelect = form.querySelector('[data-lore-type]');
    const contentInput = form.querySelector('[data-lore-content]');
    const visibilitySelect = form.querySelector('[data-lore-visibility]');
    const cancelButton = form.querySelector('[data-lore-cancel]');
    const submitButton = form.querySelector('button[type="submit"]');

    let systems = [];
    let items = [];
    let selectedSystemId = '';
    let editingId = null;
    let slugTouched = false;
    let busy = false;

    function setMessage(text, isError = false) {
        message.textContent = text;
        message.classList.toggle('catalog__message--error', isError);
    }

    function showLogin() {
        login.hidden = false;
        list.hidden = true;
        form.hidden = true;
        if (createButton) createButton.hidden = true;
    }

    function fail(error) {
        const text = error instanceof Error ? error.message : 'Не удалось выполнить действие.';

        setMessage(text, true);
        showNotice(text, 'error');

        if (error?.status === 401) showLogin();
    }

    function lorePath(entryId = null) {
        const base = `/game-systems/${encodeURIComponent(selectedSystemId)}/lore`;

        return entryId ? `${base}/${encodeURIComponent(entryId)}` : base;
    }

    function canEdit(item) {
        return Boolean(currentUser && item.owner_id && item.owner_id === currentUser);
    }

    function renderCard(entry) {
        const card = element('article', '', 'catalog__card');
        const head = element('div', '', 'catalog__card-head');

        head.append(element('h2', entry.title || 'Без названия'), visibilityBadge(entry.visibility_scope));
        card.append(head);

        card.append(element('p', TYPE_LABELS[entry.entry_type] || entry.entry_type, 'catalog__eyebrow'));

        if (entry.content) {
            const text = entry.content.length > 400 ? `${entry.content.slice(0, 400)}…` : entry.content;

            card.append(element('p', text, 'catalog__card-text'));
        }

        if (canEdit(entry)) {
            const actions = element('div', '', 'catalog__card-actions');
            const edit = element('button', 'Изменить', 'btn btn-outline-primary btn-sm');
            const remove = element('button', 'Удалить', 'btn btn-danger btn-sm');

            edit.type = 'button';
            remove.type = 'button';

            edit.addEventListener('click', () => openForm(entry), { signal });
            remove.addEventListener('click', () => removeEntry(entry), { signal });

            actions.append(edit, remove);
            card.append(actions);
        }

        return card;
    }

    function render() {
        const query = search.value.trim().toLowerCase();
        const visible = query
            ? items.filter((item) => [item.title, item.content, item.slug]
                .filter(Boolean)
                .some((value) => String(value).toLowerCase().includes(query)))
            : items;

        list.replaceChildren();

        if (!visible.length) {
            list.append(element('p', items.length ? 'Ничего не найдено.' : 'Статей пока нет.', 'catalog__empty'));
            return;
        }

        for (const entry of visible) list.append(renderCard(entry));
    }

    function openForm(entry = null) {
        editingId = entry?.id ?? null;
        slugTouched = Boolean(entry);

        if (formTitle) formTitle.textContent = entry ? 'Правка статьи' : 'Новая статья';
        if (titleInput) titleInput.value = entry?.title ?? '';
        if (slugInput) slugInput.value = entry?.slug ?? '';
        if (typeSelect) typeSelect.value = entry?.entry_type || 'location';
        if (contentInput) contentInput.value = entry?.content ?? '';
        if (visibilitySelect) visibilitySelect.value = entry?.visibility_scope === 'public' ? 'public' : 'private';

        form.hidden = false;
        titleInput?.focus();
    }

    function closeForm() {
        editingId = null;
        form.hidden = true;
        form.reset();

        if (typeSelect) typeSelect.value = 'location';
        if (visibilitySelect) visibilitySelect.value = 'private';
    }

    async function loadSystems() {
        if (!currentUser) {
            setMessage('Войдите, чтобы открыть лор игровых систем.');
            showLogin();
            return;
        }

        setMessage('Загрузка списка систем…');

        try {
            const data = await requestCatalog('/game-systems');
            systems = Array.isArray(data) ? data : [];
        } catch (error) {
            systems = [];
            fail(error);
            return;
        }

        selectedSystemId = fillSystemSelect(systemSelect, systems, selectedSystemId);

        if (!selectedSystemId) {
            setMessage('Нет доступных игровых систем.');
            list.replaceChildren();
            return;
        }

        await loadItems();
    }

    async function loadItems() {
        if (busy || !selectedSystemId) return;

        busy = true;
        setMessage('Загрузка…');

        try {
            const data = await requestCatalog(`${lorePath()}?limit=200`);
            items = Array.isArray(data) ? data : [];

            render();
            setMessage(items.length ? `Статей: ${items.length}` : 'В этой системе пока нет статей лора.');
        } catch (error) {
            items = [];
            render();
            fail(error);
        } finally {
            busy = false;
        }
    }

    async function removeEntry(entry) {
        if (!window.confirm(`Удалить статью «${entry.title || 'без названия'}»?`)) return;

        try {
            await requestCatalog(lorePath(entry.id), 'DELETE');
            showNotice('Статья удалена', 'success');
            await loadItems();
        } catch (error) {
            fail(error);
        }
    }

    if (createButton) createButton.addEventListener('click', () => openForm(), { signal });

    reloadButton.addEventListener('click', () => loadItems(), { signal });
    systemSelect.addEventListener('change', () => {
        selectedSystemId = systemSelect.value;
        loadItems();
    }, { signal });
    search.addEventListener('input', render, { signal });
    cancelButton?.addEventListener('click', closeForm, { signal });

    titleInput?.addEventListener('input', () => {
        if (!slugTouched && slugInput) slugInput.value = slugify(titleInput.value);
    }, { signal });

    slugInput?.addEventListener('input', () => {
        slugTouched = true;
    }, { signal });

    form.addEventListener('submit', async (event) => {
        event.preventDefault();

        if (!selectedSystemId) return;

        const payload = {
            title: (titleInput?.value || '').trim(),
            slug: (slugInput?.value || '').trim() || slugify(titleInput?.value || ''),
            content: (contentInput?.value || '').trim(),
            entry_type: typeSelect?.value || 'other',
            visibility_scope: visibilitySelect?.value === 'public' ? 'public' : 'private'
        };

        if (!payload.title || !payload.slug || !payload.content) {
            setMessage('Заполните заголовок, код и текст статьи.', true);
            return;
        }

        if (submitButton) submitButton.disabled = true;

        try {
            if (editingId) {
                await requestCatalog(lorePath(editingId), 'PATCH', payload);
            } else {
                await requestCatalog(lorePath(), 'POST', payload);
            }

            closeForm();
            showNotice('Сохранено', 'success');
            await loadItems();
        } catch (error) {
            fail(error);
        } finally {
            if (submitButton) submitButton.disabled = false;
        }
    }, { signal });

    loadSystems();
}
