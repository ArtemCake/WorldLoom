// frontend/src/js/features/catalog/npcs-page.js

import { requestCatalog } from './api.js';
import { element } from '../../shared/dom/elements.js';
import { showNotice } from '../../shared/ui/notifications.js';
import { badge, fillSystemSelect, visibilityBadge } from './shared.js';

const initializedRoots = new WeakSet();

export function initCatalogNpcs() {
    for (const root of document.querySelectorAll('[data-catalog-npcs]')) {
        mountNpcs(root);
    }
}

function mountNpcs(root) {
    if (initializedRoots.has(root)) return;

    const currentUser = root.dataset.currentUser || '';

    const message = root.querySelector('[data-catalog-message]');
    const login = root.querySelector('[data-catalog-login]');
    const list = root.querySelector('[data-catalog-list]');
    const systemSelect = root.querySelector('[data-catalog-system]');
    const search = root.querySelector('[data-catalog-search]');
    const createButton = root.querySelector('[data-npc-create]');
    const reloadButton = root.querySelector('[data-catalog-reload]');
    const form = root.querySelector('[data-npc-form]');

    if (!message || !login || !list || !systemSelect || !search || !reloadButton || !form) return;

    initializedRoots.add(root);

    const { signal } = new AbortController();

    const formTitle = form.querySelector('[data-npc-form-title]');
    const nameInput = form.querySelector('[data-npc-name]');
    const levelInput = form.querySelector('[data-npc-level]');
    const armorInput = form.querySelector('[data-npc-armor-class]');
    const hitsInput = form.querySelector('[data-npc-hit-points]');
    const descriptionInput = form.querySelector('[data-npc-description]');
    const visibilitySelect = form.querySelector('[data-npc-visibility]');
    const cancelButton = form.querySelector('[data-npc-cancel]');
    const submitButton = form.querySelector('button[type="submit"]');

    let systems = [];
    let items = [];
    let selectedSystemId = '';
    let editingId = null;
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

    function npcPath(npcId = null) {
        const base = `/game-systems/${encodeURIComponent(selectedSystemId)}/npcs`;

        return npcId ? `${base}/${encodeURIComponent(npcId)}` : base;
    }

    function canEdit(item) {
        return Boolean(currentUser && item.owner_id && item.owner_id === currentUser);
    }

    function renderCard(npc) {
        const card = element('article', '', 'catalog__card');
        const head = element('div', '', 'catalog__card-head');

        head.append(element('h2', npc.name || 'Без имени'), visibilityBadge(npc.visibility_scope));

        if (npc.is_homebrew) head.append(badge('Хомбрю', 'homebrew'));

        card.append(head);

        if (npc.description) {
            card.append(element('p', npc.description, 'catalog__card-text'));
        }

        const facts = [
            ['Уровень', npc.level],
            ['КБ', npc.armor_class],
            ['Хиты', npc.hit_points],
            ['Мировоззрение', npc.alignment]
        ].filter(([, value]) => value !== null && value !== undefined && value !== '');

        if (facts.length) {
            const dl = element('dl', '', 'catalog__facts');

            for (const [label, value] of facts) {
                const row = element('div', '', 'catalog__fact');

                row.append(element('dt', label), element('dd', String(value)));
                dl.append(row);
            }

            card.append(dl);
        }

        if (Array.isArray(npc.tags) && npc.tags.length) {
            const tags = element('p', npc.tags.map((tag) => tag.name).join(', '), 'catalog__tags');

            card.append(tags);
        }

        if (canEdit(npc)) {
            const actions = element('div', '', 'catalog__card-actions');
            const edit = element('button', 'Изменить', 'btn btn-outline-primary btn-sm');
            const remove = element('button', 'Удалить', 'btn btn-danger btn-sm');

            edit.type = 'button';
            remove.type = 'button';

            edit.addEventListener('click', () => openForm(npc), { signal });
            remove.addEventListener('click', () => removeNpc(npc), { signal });

            actions.append(edit, remove);
            card.append(actions);
        }

        return card;
    }

    function render() {
        const query = search.value.trim().toLowerCase();
        const visible = query
            ? items.filter((item) => [item.name, item.description, item.alignment]
                .filter(Boolean)
                .some((value) => String(value).toLowerCase().includes(query)))
            : items;

        list.replaceChildren();

        if (!visible.length) {
            list.append(element('p', items.length ? 'Ничего не найдено.' : 'NPC пока нет.', 'catalog__empty'));
            return;
        }

        for (const npc of visible) list.append(renderCard(npc));
    }

    function openForm(npc = null) {
        editingId = npc?.id ?? null;

        if (formTitle) formTitle.textContent = npc ? 'Правка NPC' : 'Новый NPC';
        if (nameInput) nameInput.value = npc?.name ?? '';
        if (levelInput) levelInput.value = npc?.level ?? 1;
        if (armorInput) armorInput.value = npc?.armor_class ?? 10;
        if (hitsInput) hitsInput.value = npc?.hit_points ?? 1;
        if (descriptionInput) descriptionInput.value = npc?.description ?? '';
        if (visibilitySelect) visibilitySelect.value = npc?.visibility_scope === 'public' ? 'public' : 'private';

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
            setMessage('Войдите, чтобы открыть каталог NPC.');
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
            const data = await requestCatalog(`${npcPath()}?limit=200`);
            items = Array.isArray(data) ? data : [];

            render();
            setMessage(items.length ? `NPC: ${items.length}` : 'В этой системе пока нет NPC.');
        } catch (error) {
            items = [];
            render();
            fail(error);
        } finally {
            busy = false;
        }
    }

    async function removeNpc(npc) {
        if (!window.confirm(`Удалить NPC «${npc.name || 'без имени'}»?`)) return;

        try {
            await requestCatalog(npcPath(npc.id), 'DELETE');
            showNotice('NPC удалён', 'success');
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

    form.addEventListener('submit', async (event) => {
        event.preventDefault();

        if (!selectedSystemId) return;

        const payload = {
            name: (nameInput?.value || '').trim(),
            level: Number(levelInput?.value || 0),
            armor_class: Number(armorInput?.value || 0),
            hit_points: Number(hitsInput?.value || 0),
            description: (descriptionInput?.value || '').trim() || null,
            visibility_scope: visibilitySelect?.value === 'public' ? 'public' : 'private'
        };

        if (!payload.name) {
            setMessage('Укажите имя NPC.', true);
            return;
        }

        if (submitButton) submitButton.disabled = true;

        try {
            if (editingId) {
                await requestCatalog(npcPath(editingId), 'PATCH', payload);
            } else {
                await requestCatalog(npcPath(), 'POST', payload);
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
