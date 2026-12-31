// frontend/src/js/features/characters/my-characters-page.js

// Страница «Мои персонажи»: список шаблонов, создание по опубликованной
// механике, редактирование состояния, переименование, удаление и копия в игру.
// Данные приходят из JSON-API через requestCatalog; профиль правил ищется
// по публикации механики среди доступных систем и кешируется на время сессии.

import { requestCatalog } from '../catalog/api.js';
import { fillSystemSelect } from '../catalog/shared.js';
import { element } from '../../shared/dom/elements.js';
import { showNotice } from '../../shared/ui/notifications.js';
import {
    buildSheetCopyPayload,
    buildStateChanges,
    compatibleGames,
    groupDefinitionsBySection,
    validateCharacterName
} from './characters-values.js';

const initializedRoots = new WeakSet();
const PAGE_SIZE = 50;

export function initCharactersPage() {
    for (const root of document.querySelectorAll('[data-characters-page]')) {
        mountCharactersPage(root);
    }
}

function mountCharactersPage(root) {
    if (initializedRoots.has(root)) return;

    const currentUser = root.dataset.currentUser || '';

    const message = root.querySelector('[data-characters-message]');
    const login = root.querySelector('[data-characters-login]');
    const content = root.querySelector('[data-characters-content]');
    const createForm = root.querySelector('[data-character-create-form]');
    const nameInput = root.querySelector('[data-character-name]');
    const systemSelect = root.querySelector('[data-character-system]');
    const createHint = root.querySelector('[data-character-create-hint]');
    const list = root.querySelector('[data-character-list]');
    const moreButton = root.querySelector('[data-character-more]');
    const card = root.querySelector('[data-character-card]');
    const title = root.querySelector('[data-character-title]');
    const revisionBadge = root.querySelector('[data-character-revision]');
    const closeButton = root.querySelector('[data-character-close]');
    const renameForm = root.querySelector('[data-character-rename-form]');
    const renameInput = root.querySelector('[data-character-rename]');
    const stateForm = root.querySelector('[data-character-state-form]');
    const stateFields = root.querySelector('[data-character-state-fields]');
    const stateMessage = root.querySelector('[data-character-state-message]');
    const stateSave = root.querySelector('[data-character-state-save]');
    const derivedList = root.querySelector('[data-character-derived]');
    const sheetHint = root.querySelector('[data-character-sheet-hint]');
    const sheetGameSelect = root.querySelector('[data-character-sheet-game]');
    const sheetNote = root.querySelector('[data-character-sheet-note]');
    const sheetCopy = root.querySelector('[data-character-sheet-copy]');
    const deleteButton = root.querySelector('[data-character-delete]');

    if (!message || !login || !content || !createForm || !nameInput || !systemSelect || !createHint
        || !list || !moreButton || !card || !title || !revisionBadge || !closeButton || !renameForm
        || !renameInput || !stateForm || !stateFields || !stateMessage || !stateSave || !derivedList
        || !sheetHint || !sheetGameSelect || !sheetNote || !sheetCopy || !deleteButton) return;

    initializedRoots.add(root);

    const { signal } = new AbortController();

    let systems = [];
    let characters = [];
    let nextOffset = null;
    let selected = null;
    let games = null;
    let busy = false;

    // rules_version_id -> {systemId, mechanic}
    const profileCache = new Map();

    function setMessage(text, isError = false) {
        message.textContent = text;
        message.classList.toggle('catalog__message--error', isError);
    }

    function setStateMessage(text, isError = false) {
        stateMessage.hidden = !text;
        stateMessage.textContent = text || '';
        stateMessage.classList.toggle('catalog__message--error', isError);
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

    function findSummary(characterId) {
        return characters.find((item) => item.id === characterId) ?? null;
    }

    function renderList() {
        list.replaceChildren();

        if (!characters.length) {
            empty(list, 'Шаблонов пока нет. Создайте первого персонажа.');
            moreButton.hidden = true;
            return;
        }

        for (const character of characters) {
            const row = element('li', '', 'catalog__person');
            const identity = element('div', '', 'catalog__person-identity');

            identity.append(element('span', character.name, 'catalog__person-name'));
            identity.append(badge(`рев. ${character.revision}`));

            if (!character.has_stored_state) identity.append(badge('без состояния', 'private'));

            row.append(identity);

            const actions = element('div', '', 'catalog__person-actions');

            actions.append(actionButton('Открыть', 'btn btn-primary btn-sm', () => openCharacter(character)));
            actions.append(actionButton('Удалить', 'btn btn-danger btn-sm', () => deleteCharacter(character.id)));
            row.append(actions);
            list.append(row);
        }

        moreButton.hidden = nextOffset === null;
    }

    function badge(text, modifier = '') {
        const node = element('span', text, 'catalog__badge');

        if (modifier) node.classList.add(`catalog__badge--${modifier}`);

        return node;
    }

    async function loadPage() {
        if (busy) return;

        busy = true;
        setMessage('Загрузка…');

        try {
            const [systemList, characterPage] = await Promise.all([
                requestCatalog('/game-systems'),
                requestCatalog(`/characters?limit=${PAGE_SIZE}`)
            ]);

            systems = Array.isArray(systemList) ? systemList : [];
            characters = Array.isArray(characterPage?.items) ? characterPage.items : [];
            nextOffset = characterPage?.next_offset ?? null;

            fillSystemSelect(systemSelect, systems, null);
            renderList();
            content.hidden = false;
            setMessage('Данные обновлены.');
        } catch (error) {
            fail(error);
        } finally {
            busy = false;
        }
    }

    async function loadMore() {
        if (nextOffset === null || busy) return;

        busy = true;

        try {
            const page = await requestCatalog(`/characters?limit=${PAGE_SIZE}&offset=${nextOffset}`);

            characters = characters.concat(Array.isArray(page?.items) ? page.items : []);
            nextOffset = page?.next_offset ?? null;
            renderList();
        } catch (error) {
            fail(error);
        } finally {
            busy = false;
        }
    }

    async function refreshList() {
        const page = await requestCatalog(`/characters?limit=${PAGE_SIZE}`);

        characters = Array.isArray(page?.items) ? page.items : [];
        nextOffset = page?.next_offset ?? null;
        renderList();
    }

    async function resolveProfile(versionId) {
        if (!versionId) return null;
        if (profileCache.has(versionId)) return profileCache.get(versionId);

        // Публикация принадлежит одной системе; среди доступных систем
        // ищем ту, где она существует. Остальные ответят 404.
        const results = await Promise.allSettled(
            systems.map((system) => requestCatalog(
                `/game-systems/items/${encodeURIComponent(system.id)}/mechanic/versions/${encodeURIComponent(versionId)}`
            ).then((version) => ({ systemId: system.id, mechanic: version?.mechanic ?? null })))
        );

        for (const result of results) {
            if (result.status === 'fulfilled' && result.value?.mechanic) {
                profileCache.set(versionId, result.value);
                return result.value;
            }
        }

        return null;
    }

    async function openCharacter(summary) {
        if (busy) return;

        busy = true;
        setMessage('Загрузка персонажа…');

        try {
            const read = await requestCatalog(`/characters/${encodeURIComponent(summary.id)}`);
            const state = read?.calculated_state;

            if (!state) throw new Error('Сервер вернул карточку без состояния.');

            const profile = await resolveProfile(state.rules_version_id);

            selected = {
                id: read.id,
                name: read.name,
                revision: state.revision,
                rulesVersionId: state.rules_version_id,
                attributes: state.state?.attributes ?? {},
                derived: state.derived ?? {},
                profile
            };

            renderCard();
            card.hidden = false;
            setStateMessage('');
            card.scrollIntoView({ behavior: 'smooth', block: 'start' });
            setMessage('Персонаж открыт.');
        } catch (error) {
            fail(error);
        } finally {
            busy = false;
        }
    }

    function attributeDefinitions() {
        return selected?.profile?.mechanic?.calculations?.attributes ?? {};
    }

    function renderStateForm() {
        stateFields.replaceChildren();

        const definitions = attributeDefinitions();

        if (!selected?.profile) {
            stateFields.append(element(
                'p',
                'Публикация правил недоступна: показаны сохранённые значения без подписей. '
                + 'Редактирование состояния и копирование в игру отключены.',
                'catalog__card-text'
            ));

            const raw = element('dl', '', 'catalog__facts');

            for (const [code, value] of Object.entries(selected?.attributes ?? {})) {
                const row = element('div', '', 'catalog__fact');

                row.append(element('dt', code), element('dd', String(value)));
                raw.append(row);
            }

            stateFields.append(raw);
            stateSave.hidden = true;
            return;
        }

        stateSave.hidden = false;

        const groups = groupDefinitionsBySection(definitions);

        if (!groups.length) {
            stateFields.append(element('p', 'В публикации нет характеристик.', 'catalog__card-text'));
            return;
        }

        for (const group of groups) {
            const fieldset = element('fieldset', '', 'character-state__group');

            fieldset.append(element('legend', group.section));

            const grid = element('div', '', 'character-state__grid');

            for (const { code, definition } of group.entries) {
                grid.append(attributeField(code, definition));
            }

            fieldset.append(grid);
            stateFields.append(fieldset);
        }
    }

    function attributeField(code, definition) {
        const wrap = element('label', '', 'catalog__field');
        const currentValue = Number.isInteger(selected.attributes[code])
            ? selected.attributes[code]
            : (selected.profile.mechanic?.initial_attributes?.[code] ?? 0);

        wrap.append(element('span', definition.label || code));

        if (definition.field_type === 'choice' && (definition.choices ?? []).length) {
            const select = element('select');

            select.dataset.attributeCode = code;

            for (const choice of definition.choices) {
                const option = element('option', choice.label);

                option.value = String(choice.value);
                select.append(option);
            }

            select.value = String(currentValue);
            wrap.append(select);
            return wrap;
        }

        const input = element('input');

        input.type = 'number';
        input.step = '1';
        input.dataset.attributeCode = code;

        if (Number.isInteger(definition.min_value)) input.min = String(definition.min_value);
        if (Number.isInteger(definition.max_value)) input.max = String(definition.max_value);

        input.value = String(currentValue);
        wrap.append(input);
        return wrap;
    }

    function renderDerived() {
        derivedList.replaceChildren();

        const derivedDefinitions = selected?.profile?.mechanic?.calculations?.derived ?? {};
        const codes = Object.keys(selected?.derived ?? {});

        if (!codes.length) {
            derivedList.append(element('p', 'Производных показателей нет.', 'catalog__empty'));
            return;
        }

        for (const code of codes) {
            const definition = derivedDefinitions[code];
            const row = element('div', '', 'catalog__fact');

            row.append(element('dt', definition?.label || code), element('dd', String(selected.derived[code])));
            derivedList.append(row);
        }
    }

    async function loadGames() {
        if (games !== null) return games;

        try {
            const data = await requestCatalog('/games/list');

            games = Array.isArray(data) ? data : [];
        } catch {
            games = [];
        }

        return games;
    }

    async function renderSheetCopy() {
        const characterId = selected?.id ?? null;
        const allGames = await loadGames();

        // Пользователь мог переключить персонажа, пока грузился список игр.
        if (!selected || selected.id !== characterId) return;

        const compatible = compatibleGames(allGames, selected.rulesVersionId);

        sheetGameSelect.replaceChildren();

        if (!compatible.length) {
            sheetGameSelect.append(element('option', 'Нет игр с этой публикацией правил'));
            sheetGameSelect.disabled = true;
            sheetCopy.disabled = true;
            sheetHint.textContent = 'Копирование возможно в игру, где закреплена та же публикация правил.';
            return;
        }

        sheetGameSelect.disabled = false;
        sheetCopy.disabled = false;
        sheetHint.textContent = 'Шаблон копируется в игру с той же публикацией правил; инвентарь и заклинания не копируются.';

        for (const game of compatible) {
            const option = element('option', game.title || 'Без названия');

            option.value = game.id;
            sheetGameSelect.append(option);
        }
    }

    function renderCard() {
        title.textContent = selected.name;
        revisionBadge.textContent = `рев. ${selected.revision}`;
        renameInput.value = selected.name;
        sheetNote.value = '';
        renderStateForm();
        renderDerived();
        renderSheetCopy();
    }

    async function submitCreate() {
        const name = validateCharacterName(nameInput.value);
        const systemId = systemSelect.value;

        if (!systemId) throw new Error('Выберите игровую систему.');

        const published = await requestCatalog(
            `/game-systems/items/${encodeURIComponent(systemId)}/mechanic/latest`
        );

        if (!published?.version) {
            throw new Error('У системы нет опубликованной механики. Опубликуйте её в редакторе системы.');
        }

        const created = await requestCatalog('/characters', 'POST', {
            name,
            rules_version_id: published.version.id
        });

        profileCache.set(published.version.id, { systemId, mechanic: published.version.mechanic });
        nameInput.value = '';
        await refreshList();
        showNotice('Персонаж создан', 'success');
        await openCharacter({ id: created.id });
    }

    async function submitState() {
        if (!selected?.profile) return;

        const formValues = {};

        for (const input of stateFields.querySelectorAll('[data-attribute-code]')) {
            formValues[input.dataset.attributeCode] = input.value;
        }

        const changes = buildStateChanges(attributeDefinitions(), selected.attributes, formValues);

        if (!changes) {
            setStateMessage('Значения не изменились.');
            return;
        }

        const updated = await requestCatalog(`/characters/${encodeURIComponent(selected.id)}/state`, 'PATCH', {
            expected_revision: selected.revision,
            expected_rules_version_id: selected.rulesVersionId,
            changes
        });

        selected.revision = updated.revision;
        selected.attributes = updated.state?.attributes ?? {};
        selected.derived = updated.derived ?? {};

        const summary = findSummary(selected.id);

        if (summary) summary.revision = updated.revision;

        renderCard();
        renderList();
        setStateMessage('Состояние сохранено.');
        showNotice('Состояние сохранено', 'success');
    }

    async function submitRename() {
        const name = validateCharacterName(renameInput.value);
        const summary = await requestCatalog(`/characters/${encodeURIComponent(selected.id)}/metadata`, 'PATCH', {
            expected_revision: selected.revision,
            name
        });

        selected.name = summary.name;

        const item = findSummary(selected.id);

        if (item) item.name = summary.name;

        title.textContent = summary.name;
        renameInput.value = summary.name;
        renderList();
        showNotice('Имя сохранено', 'success');
    }

    async function deleteCharacter(characterId) {
        const summary = findSummary(characterId);

        if (!summary) return;
        if (!window.confirm(`Удалить шаблон «${summary.name}»? Игровые листы, созданные из него, останутся.`)) return;

        try {
            await requestCatalog(`/characters/${encodeURIComponent(characterId)}`, 'DELETE', {
                expected_revision: summary.revision
            });

            characters = characters.filter((item) => item.id !== characterId);

            if (selected?.id === characterId) {
                selected = null;
                card.hidden = true;
            }

            renderList();
            showNotice('Шаблон удалён', 'success');
        } catch (error) {
            fail(error);
        }
    }

    async function submitSheetCopy() {
        const payload = buildSheetCopyPayload(
            selected.id,
            selected.revision,
            selected.rulesVersionId,
            sheetGameSelect.value,
            sheetNote.value
        );

        const sheet = await requestCatalog(`/characters/${encodeURIComponent(selected.id)}/sheets`, 'POST', payload);

        sheetNote.value = '';
        showNotice('Лист создан в игре', 'success');
        setMessage(`Лист персонажа создан (ревизия ${sheet?.calculated_state?.revision ?? 1}).`);
    }

    createForm.addEventListener('submit', async (event) => {
        event.preventDefault();

        try {
            await submitCreate();
        } catch (error) {
            fail(error);
        }
    }, { signal });

    systemSelect.addEventListener('change', () => {
        const hasSystems = systems.some((system) => system.id === systemSelect.value);

        createHint.textContent = hasSystems
            ? 'Выберите систему с опубликованной механикой — она задаст доступные характеристики.'
            : 'Нет доступных систем. Сначала создайте игровую систему.';
    }, { signal });

    moreButton.addEventListener('click', loadMore, { signal });

    closeButton.addEventListener('click', () => {
        selected = null;
        card.hidden = true;
    }, { signal });

    stateForm.addEventListener('submit', async (event) => {
        event.preventDefault();

        try {
            await submitState();
        } catch (error) {
            setStateMessage(error instanceof Error ? error.message : 'Не удалось сохранить состояние.', true);
            fail(error);
        }
    }, { signal });

    renameForm.addEventListener('submit', async (event) => {
        event.preventDefault();

        try {
            await submitRename();
        } catch (error) {
            fail(error);
        }
    }, { signal });

    sheetCopy.addEventListener('click', async () => {
        try {
            await submitSheetCopy();
        } catch (error) {
            fail(error);
        }
    }, { signal });

    deleteButton.addEventListener('click', async () => {
        if (!selected) return;

        await deleteCharacter(selected.id);
    }, { signal });

    if (!currentUser) {
        setMessage('Войдите, чтобы управлять своими персонажами.');
        showLogin();
        return;
    }

    loadPage();
}