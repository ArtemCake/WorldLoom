// frontend/src/js/features/catalog/reference-page.js

import { requestCatalog } from './api.js';
import { element } from '../../shared/dom/elements.js';
import { showNotice } from '../../shared/ui/notifications.js';
import { badge, fillSystemSelect, itemFacts, slugify, visibilityBadge } from './shared.js';

const initializedRoots = new WeakSet();

/*
 * Виды, которые можно создавать из общей формы: у них обязательные поля
 * сводятся к названию, коду и описанию. Заклинания и подклассы требуют
 * class_id/время накладывания, происхождения и существа — родительских
 * справочников, поэтому для них форма пока не показывается.
 */
const CREATABLE = new Set([
    'races',
    'classes',
    'backgrounds',
    'feats',
    'magic-schools',
    'abilities',
    'effects',
    'languages',
    'damage-types'
]);

export function initCatalogReference() {
    for (const root of document.querySelectorAll('[data-catalog-reference]')) {
        mountReference(root);
    }
}

function mountReference(root) {
    if (initializedRoots.has(root)) return;

    const kind = root.dataset.catalogKind || '';
    const currentUser = root.dataset.currentUser || '';

    const message = root.querySelector('[data-catalog-message]');
    const login = root.querySelector('[data-catalog-login]');
    const list = root.querySelector('[data-catalog-list]');
    const systemSelect = root.querySelector('[data-catalog-system]');
    const search = root.querySelector('[data-catalog-search]');
    const createButton = root.querySelector('[data-catalog-create]');
    const reloadButton = root.querySelector('[data-catalog-reload]');
    const form = root.querySelector('[data-catalog-form]');

    if (!kind || !message || !login || !list || !systemSelect || !search || !reloadButton || !form) return;

    initializedRoots.add(root);

    const { signal } = new AbortController();

    const formTitle = form.querySelector('[data-catalog-form-title]');
    const idInput = form.querySelector('[data-catalog-id]');
    const nameInput = form.querySelector('[data-catalog-name]');
    const slugInput = form.querySelector('[data-catalog-slug]');
    const descriptionInput = form.querySelector('[data-catalog-description]');
    const visibilitySelect = form.querySelector('[data-catalog-visibility]');
    const cancelButton = form.querySelector('[data-catalog-cancel]');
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

    function referencePath(itemId = null) {
        const base = `/game-systems/${encodeURIComponent(selectedSystemId)}/reference/${encodeURIComponent(kind)}`;

        return itemId ? `${base}/${encodeURIComponent(itemId)}` : base;
    }

    function canEdit(item) {
        return Boolean(currentUser && item.owner_id && item.owner_id === currentUser);
    }

    function renderCard(item) {
        const card = element('article', '', 'catalog__card');
        const head = element('div', '', 'catalog__card-head');
        const title = element('h2', item.name || item.title || 'Без названия');

        head.append(title, visibilityBadge(item.visibility_scope));

        if (item.is_homebrew) head.append(badge('Хомбрю', 'homebrew'));

        card.append(head);

        if (item.description) {
            card.append(element('p', item.description, 'catalog__card-text'));
        }

        const facts = itemFacts(kind, item);

        if (facts.length) {
            const dl = element('dl', '', 'catalog__facts');

            for (const [label, value] of facts) {
                const row = element('div', '', 'catalog__fact');

                row.append(element('dt', label), element('dd', value));
                dl.append(row);
            }

            card.append(dl);
        }

        if (canEdit(item)) {
            const actions = element('div', '', 'catalog__card-actions');
            const edit = element('button', 'Изменить', 'btn btn-outline-primary btn-sm');
            const remove = element('button', 'Удалить', 'btn btn-danger btn-sm');

            edit.type = 'button';
            remove.type = 'button';

            edit.addEventListener('click', () => openForm(item), { signal });
            remove.addEventListener('click', () => removeItem(item), { signal });

            actions.append(edit, remove);
            card.append(actions);
        }

        return card;
    }

    function render() {
        const query = search.value.trim().toLowerCase();
        const visible = query
            ? items.filter((item) => [item.name, item.slug, item.description]
                .filter(Boolean)
                .some((value) => String(value).toLowerCase().includes(query)))
            : items;

        list.replaceChildren();

        if (!visible.length) {
            list.append(element('p', items.length ? 'Ничего не найдено.' : 'Записей пока нет.', 'catalog__empty'));
            return;
        }

        for (const item of visible) list.append(renderCard(item));
    }

    function openForm(item = null) {
        editingId = item?.id ?? null;
        slugTouched = Boolean(item);

        if (formTitle) formTitle.textContent = item ? 'Правка записи' : 'Новая запись';
        if (idInput) idInput.value = item?.id ?? '';
        if (nameInput) nameInput.value = item?.name ?? '';
        if (slugInput) slugInput.value = item?.slug ?? '';
        if (descriptionInput) descriptionInput.value = item?.description ?? '';
        if (visibilitySelect) visibilitySelect.value = item?.visibility_scope === 'public' ? 'public' : 'private';

        form.hidden = false;
        nameInput?.focus();
    }

    function closeForm() {
        editingId = null;
        form.hidden = true;
        form.reset();

        if (visibilitySelect) visibilitySelect.value = 'private';
    }

    async function loadSystems() {
        if (!currentUser) {
            setMessage('Войдите, чтобы открыть справочники игровых систем.');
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
            setMessage('Нет доступных игровых систем. Создайте систему в каталоге игровых систем.');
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
            const data = await requestCatalog(`${referencePath()}?limit=200`);
            items = Array.isArray(data) ? data : [];

            render();
            setMessage(items.length ? `Записей: ${items.length}` : 'В этом справочнике пока нет записей.');
        } catch (error) {
            items = [];
            render();
            fail(error);
        } finally {
            busy = false;
        }
    }

    async function removeItem(item) {
        const confirmed = window.confirm(`Удалить запись «${item.name || item.title || 'без названия'}»?`);

        if (!confirmed) return;

        try {
            await requestCatalog(referencePath(item.id), 'DELETE');
            showNotice('Запись удалена', 'success');
            await loadItems();
        } catch (error) {
            fail(error);
        }
    }

    if (createButton) {
        createButton.hidden = !CREATABLE.has(kind);
        createButton.addEventListener('click', () => openForm(), { signal });
    }

    reloadButton.addEventListener('click', () => loadItems(), { signal });
    systemSelect.addEventListener('change', () => {
        selectedSystemId = systemSelect.value;
        loadItems();
    }, { signal });
    search.addEventListener('input', render, { signal });
    cancelButton?.addEventListener('click', closeForm, { signal });

    nameInput?.addEventListener('input', () => {
        if (!slugTouched && slugInput) slugInput.value = slugify(nameInput.value);
    }, { signal });

    slugInput?.addEventListener('input', () => {
        slugTouched = true;
    }, { signal });

    form.addEventListener('submit', async (event) => {
        event.preventDefault();

        if (!selectedSystemId) return;

        const payload = {
            name: (nameInput?.value || '').trim(),
            slug: (slugInput?.value || '').trim() || slugify(nameInput?.value || ''),
            description: (descriptionInput?.value || '').trim() || null,
            visibility_scope: visibilitySelect?.value === 'public' ? 'public' : 'private'
        };

        if (!payload.name || !payload.slug) {
            setMessage('Укажите название и код записи.', true);
            return;
        }

        if (submitButton) submitButton.disabled = true;

        try {
            if (editingId) {
                await requestCatalog(referencePath(editingId), 'PATCH', payload);
            } else {
                await requestCatalog(referencePath(), 'POST', payload);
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
