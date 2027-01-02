// frontend/src/js/features/characters/sheet-editor.js

// Редактор содержимого собственных игровых листов: универсальное состояние
// либо прежние боевые поля, ячейки заклинаний, заклинания, инвентарь и
// активность. Список листов приходит из GET /characters/sheets; режим
// редактора зависит от признака has_state (у листов с универсальным состоянием
// прежние боевые поля изменять нельзя). Данные — через requestCatalog.

import { requestCatalog } from '../catalog/api.js';
import { element } from '../../shared/dom/elements.js';
import { showNotice } from '../../shared/ui/notifications.js';
import {
    buildInventoryAddPayload,
    buildInventoryUpdatePayload,
    buildLegacyUpdate,
    buildSpellSlotsPayload,
    formatConditions
} from './sheet-values.js';
import { buildStateChanges, groupDefinitionsBySection } from './characters-values.js';

const initializedRoots = new WeakSet();
const PAGE_SIZE = 50;
const CATALOG_LIMIT = 200;

export function initSheetEditor() {
    for (const root of document.querySelectorAll('[data-sheet-editor]')) {
        mountSheetEditor(root);
    }
}

function mountSheetEditor(root) {
    if (initializedRoots.has(root)) return;

    const message = root.querySelector('[data-sheet-message]');
    const list = root.querySelector('[data-sheet-list]');
    const moreButton = root.querySelector('[data-sheet-more]');
    const card = root.querySelector('[data-sheet-card]');

    if (!message || !list || !moreButton || !card) return;

    initializedRoots.add(root);

    const { signal } = new AbortController();

    let sheets = [];
    let nextOffset = null;
    let selected = null;
    let busy = false;

    function setMessage(text, isError = false) {
        message.textContent = text;
        message.classList.toggle('catalog__message--error', isError);
    }

    function fail(error) {
        const text = error instanceof Error ? error.message : 'Не удалось выполнить действие.';

        setMessage(text, true);
        showNotice(text, 'error');

        // После конфликта ревизий подтягиваем актуальное значение, чтобы
        // повторное действие не повторяло тот же конфликт до перезагрузки.
        if (error?.status === 409 && selected) refreshRevision();
    }

    function badge(text, modifier = '') {
        const node = element('span', text, 'catalog__badge');

        if (modifier) node.classList.add(`catalog__badge--${modifier}`);

        return node;
    }

    function actionButton(label, className, handler) {
        const node = element('button', label, className);

        node.type = 'button';
        node.addEventListener('click', handler, { signal });

        return node;
    }

    function field(labelText, control) {
        const wrap = element('label', '', 'catalog__field');

        wrap.append(element('span', labelText), control);
        return wrap;
    }

    function numberInput(value, attrs = {}) {
        const input = element('input');

        input.type = 'number';
        input.step = '1';
        input.value = value === null || value === undefined ? '' : String(value);

        for (const [key, val] of Object.entries(attrs)) input[key] = String(val);

        return input;
    }

    function checkbox(labelText, checked) {
        const wrap = element('label', '', 'catalog__checkbox');
        const input = element('input');

        input.type = 'checkbox';
        input.checked = Boolean(checked);
        wrap.append(input, element('span', labelText));

        return { wrap, input };
    }

    async function loadSheets() {
        if (busy) return;

        busy = true;
        setMessage('Загрузка листов…');

        try {
            const page = await requestCatalog(`/characters/sheets?limit=${PAGE_SIZE}`);

            sheets = Array.isArray(page?.items) ? page.items : [];
            nextOffset = page?.next_offset ?? null;
            renderList();
            setMessage(sheets.length ? 'Листы обновлены.' : 'Игровых листов пока нет.');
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
            const page = await requestCatalog(`/characters/sheets?limit=${PAGE_SIZE}&offset=${nextOffset}`);

            sheets = sheets.concat(Array.isArray(page?.items) ? page.items : []);
            nextOffset = page?.next_offset ?? null;
            renderList();
        } catch (error) {
            fail(error);
        } finally {
            busy = false;
        }
    }

    function renderList() {
        list.replaceChildren();
        moreButton.hidden = nextOffset === null;

        if (!sheets.length) {
            list.append(element('li', 'Листов нет. Создайте лист на странице шаблонов персонажей.', 'catalog__empty'));
            return;
        }

        for (const sheet of sheets) {
            list.append(renderSheetRow(sheet));
        }
    }

    function renderSheetRow(sheet) {
        const row = element('li', '', 'catalog__person');
        const identity = element('div', '', 'catalog__person-identity');

        identity.append(element('span', sheet.character_name || 'Без шаблона', 'catalog__person-name'));
        identity.append(badge(sheet.game_title || 'Игра'));
        identity.append(badge(`рев. ${sheet.revision}`));
        identity.append(badge(sheet.has_state ? 'универсальное состояние' : 'прежние поля', sheet.has_state ? 'public' : 'private'));

        if (!sheet.is_active_in_game) identity.append(badge('неактивен', 'homebrew'));

        row.append(identity);

        const actions = element('div', '', 'catalog__person-actions');

        actions.append(actionButton('Открыть', 'btn btn-primary btn-sm', () => openSheet(sheet)));
        row.append(actions);

        return row;
    }

    async function loadCatalog(systemId, kind) {
        try {
            const data = await requestCatalog(
                `/game-systems/${encodeURIComponent(systemId)}/reference/${encodeURIComponent(kind)}?limit=${CATALOG_LIMIT}`
            );

            return Array.isArray(data) ? data : [];
        } catch {
            return [];
        }
    }

    async function loadMechanic(systemId, versionId) {
        if (!systemId || !versionId) return null;

        try {
            const version = await requestCatalog(
                `/game-systems/items/${encodeURIComponent(systemId)}/mechanic/versions/${encodeURIComponent(versionId)}`
            );

            return version?.mechanic ?? null;
        } catch {
            return null;
        }
    }

    async function openSheet(summary) {
        if (busy) return;

        busy = true;
        setMessage('Загрузка листа…');

        try {
            const useLegacy = !summary.has_state;
            const [spells, inventory] = await Promise.all([
                requestCatalog(`/characters/sheets/${encodeURIComponent(summary.id)}/spells`),
                requestCatalog(`/characters/sheets/${encodeURIComponent(summary.id)}/inventory`)
            ]);

            let mode = null;
            let revision = summary.revision;
            let rulesVersionId = null;
            let attributes = {};
            let derived = {};
            let mechanic = null;
            let legacy = null;

            if (useLegacy) {
                legacy = await requestCatalog(`/characters/sheets/${encodeURIComponent(summary.id)}/legacy`);
                mode = 'legacy';
                revision = legacy.revision;
            } else {
                const state = await requestCatalog(`/characters/sheets/${encodeURIComponent(summary.id)}/state`);

                mode = 'state';
                revision = state.revision;
                rulesVersionId = state.rules_version_id;
                attributes = state.state?.attributes ?? {};
                derived = state.derived ?? {};
                mechanic = await loadMechanic(summary.system_id, rulesVersionId);
            }

            const [spellCatalog, itemCatalog] = await Promise.all([
                loadCatalog(summary.system_id, 'spells'),
                loadCatalog(summary.system_id, 'equipment')
            ]);

            selected = {
                summary,
                mode,
                revision,
                rulesVersionId,
                attributes,
                derived,
                mechanic,
                legacy,
                spells: Array.isArray(spells) ? spells : [],
                inventory: Array.isArray(inventory) ? inventory : [],
                spellNames: toNameMap(spellCatalog),
                itemNames: toNameMap(itemCatalog),
                spellCatalog,
                itemCatalog
            };

            renderEditor();
            card.hidden = false;
            card.scrollIntoView({ behavior: 'smooth', block: 'start' });
            setMessage('Лист открыт.');
        } catch (error) {
            fail(error);
        } finally {
            busy = false;
        }
    }

    function toNameMap(entries) {
        const map = new Map();

        for (const entry of entries) {
            if (entry?.id) map.set(entry.id, entry.name || entry.slug || 'Без названия');
        }

        return map;
    }

    function nameFor(map, id) {
        return map.get(id) || id;
    }

    /** Синхронизировать ревизию листа: карточка и список листов. */
    function applyRevision(revision) {
        selected.revision = revision;

        const badgeNode = card.querySelector('[data-sheet-revision]');

        if (badgeNode) badgeNode.textContent = `рев. ${revision}`;

        const index = sheets.findIndex((sheet) => sheet.id === selected.summary.id);

        if (index !== -1) sheets[index].revision = revision;
        renderList();
    }

    async function refreshRevision() {
        if (!selected) return;

        try {
            const path = selected.mode === 'legacy'
                ? `/characters/sheets/${encodeURIComponent(selected.summary.id)}/legacy`
                : `/characters/sheets/${encodeURIComponent(selected.summary.id)}/state`;
            const read = await requestCatalog(path);

            applyRevision(read.revision);
        } catch {
            // Ревизию можно не обновить: следующее сохранение сообщит о конфликте.
        }
    }

    function renderEditor() {
        card.replaceChildren();

        const head = element('div', '', 'catalog__card-head');

        head.append(element('h2', `${selected.summary.character_name || 'Без шаблона'} — ${selected.summary.game_title || 'Игра'}`));

        const headActions = element('div', '', 'catalog__actions');
        const revisionBadge = badge(`рев. ${selected.revision}`);

        revisionBadge.dataset.sheetRevision = '1';
        headActions.append(revisionBadge);
        headActions.append(actionButton('К списку', 'btn btn-outline-primary btn-sm', closeEditor));
        head.append(headActions);
        card.append(head);

        card.append(element('p', selected.summary.version_note || '', 'catalog__card-text'));

        card.append(renderActivityRow());

        if (selected.mode === 'state') {
            card.append(renderStateSection());
            card.append(renderDerivedSection());
        } else {
            card.append(renderLegacySection());
            card.append(renderSpellSlotsSection());
        }

        card.append(renderSpellsSection());
        card.append(renderInventorySection());
    }

    function closeEditor() {
        selected = null;
        card.hidden = true;
        card.replaceChildren();
    }

    function renderActivityRow() {
        const panel = element('section', '', 'catalog__panel sheet-editor__activity');
        const { wrap, input } = checkbox('Лист активен в игре', selected.summary.is_active_in_game);

        input.addEventListener('change', async () => {
            const desired = input.checked;

            input.disabled = true;

            try {
                const read = await requestCatalog(
                    `/characters/sheets/${encodeURIComponent(selected.summary.id)}/activity`,
                    'PATCH',
                    { expected_revision: selected.revision, is_active_in_game: desired }
                );

                selected.summary.is_active_in_game = read.is_active_in_game;
                input.checked = read.is_active_in_game;

                // Бейджи активности и ревизии в списке листов обновляются вместе с карточкой.
                const index = sheets.findIndex((sheet) => sheet.id === selected.summary.id);

                if (index !== -1) sheets[index].is_active_in_game = read.is_active_in_game;
                applyRevision(read.revision);
                showNotice(read.is_active_in_game ? 'Лист активирован' : 'Лист деактивирован', 'success');
            } catch (error) {
                input.checked = !desired;
                fail(error);
            } finally {
                input.disabled = false;
            }
        }, { signal });

        panel.append(wrap);
        return panel;
    }

    // ─── Универсальное состояние ─────────────────────────────

    function attributeDefinitions() {
        return selected?.mechanic?.calculations?.attributes ?? {};
    }

    function renderStateSection() {
        const panel = element('section', '', 'catalog__panel');

        panel.append(element('h3', 'Состояние'));

        const form = element('form', '', 'catalog__form');
        const fieldsWrap = element('div', '', 'sheet-editor__state-fields');

        form.dataset.sheetStateForm = '1';
        form.append(fieldsWrap);

        const message = element('p', '', 'catalog__message');

        message.hidden = true;
        message.dataset.sheetStateMessage = '1';
        form.append(message);

        const actions = element('div', '', 'catalog__form-actions');
        const save = element('button', 'Сохранить состояние', 'btn btn-primary');

        save.type = 'submit';
        save.dataset.sheetStateSave = '1';
        actions.append(save);
        form.append(actions);

        form.addEventListener('submit', async (event) => {
            event.preventDefault();
            await submitState(form, message);
        }, { signal });

        panel.append(form);
        renderStateFields(fieldsWrap);

        return panel;
    }

    function renderStateFields(container) {
        container.replaceChildren();

        if (!selected.mechanic) {
            container.append(element(
                'p',
                'Публикация правил недоступна: показаны сохранённые значения без подписей. Редактирование отключено.',
                'catalog__card-text'
            ));

            const raw = element('dl', '', 'catalog__facts');

            for (const [code, value] of Object.entries(selected.attributes)) {
                const row = element('div', '', 'catalog__fact');

                row.append(element('dt', code), element('dd', String(value)));
                raw.append(row);
            }

            container.append(raw);

            const save = card.querySelector('[data-sheet-state-save]');

            if (save) save.hidden = true;
            return;
        }

        const groups = groupDefinitionsBySection(attributeDefinitions());

        if (!groups.length) {
            container.append(element('p', 'В публикации нет характеристик.', 'catalog__card-text'));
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
            container.append(fieldset);
        }
    }

    function attributeField(code, definition) {
        const wrap = element('label', '', 'catalog__field');
        const currentValue = Number.isInteger(selected.attributes[code])
            ? selected.attributes[code]
            : (selected.mechanic?.initial_attributes?.[code] ?? 0);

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

        const input = numberInput(currentValue);

        input.dataset.attributeCode = code;

        if (Number.isInteger(definition.min_value)) input.min = String(definition.min_value);
        if (Number.isInteger(definition.max_value)) input.max = String(definition.max_value);

        wrap.append(input);
        return wrap;
    }

    async function submitState(form, message) {
        if (!selected?.mechanic) return;

        const formValues = {};

        for (const input of form.querySelectorAll('[data-attribute-code]')) {
            formValues[input.dataset.attributeCode] = input.value;
        }

        let changes;

        try {
            changes = buildStateChanges(attributeDefinitions(), selected.attributes, formValues);
        } catch (error) {
            message.hidden = false;
            message.textContent = error.message;
            message.classList.add('catalog__message--error');
            return;
        }

        if (!changes) {
            message.hidden = false;
            message.textContent = 'Значения не изменились.';
            message.classList.remove('catalog__message--error');
            return;
        }

        try {
            const updated = await requestCatalog(
                `/characters/sheets/${encodeURIComponent(selected.summary.id)}/state`,
                'PATCH',
                {
                    expected_revision: selected.revision,
                    expected_rules_version_id: selected.rulesVersionId,
                    changes
                }
            );

            selected.attributes = updated.state?.attributes ?? {};
            selected.derived = updated.derived ?? {};

            applyRevision(updated.revision);

            renderStateFields(form.querySelector('.sheet-editor__state-fields'));
            renderDerivedSection();
            message.hidden = false;
            message.textContent = 'Состояние сохранено.';
            message.classList.remove('catalog__message--error');
            showNotice('Состояние сохранено', 'success');
        } catch (error) {
            message.hidden = false;
            message.textContent = error instanceof Error ? error.message : 'Не удалось сохранить состояние.';
            message.classList.add('catalog__message--error');
            fail(error);
        }
    }

    function renderDerivedSection() {
        const panel = element('section', '', 'catalog__panel');

        panel.append(element('h3', 'Производные показатели'));

        const dl = element('dl', '', 'catalog__facts');
        const codes = Object.keys(selected.derived ?? {});

        if (!codes.length) {
            dl.append(element('p', 'Производных показателей нет.', 'catalog__empty'));
            panel.append(dl);
            return panel;
        }

        const derivedDefinitions = selected.mechanic?.calculations?.derived ?? {};

        for (const code of codes) {
            const row = element('div', '', 'catalog__fact');

            row.append(element('dt', derivedDefinitions[code]?.label || code), element('dd', String(selected.derived[code])));
            dl.append(row);
        }

        panel.append(dl);
        return panel;
    }

    // ─── Прежние боевые поля ─────────────────────────────────

    function renderLegacySection() {
        const panel = element('section', '', 'catalog__panel');

        panel.append(element('h3', 'Боевые поля'));

        const legacy = selected.legacy ?? {};
        const form = element('form', '', 'catalog__form');

        form.dataset.sheetLegacyForm = '1';

        const hpCurrent = numberInput(legacy.hp_current, { min: 0 });

        hpCurrent.dataset.legacyField = 'hpCurrent';
        const hpTemp = numberInput(legacy.hp_temp, { min: 0 });

        hpTemp.dataset.legacyField = 'hpTemp';
        const deathSuccess = numberInput(legacy.death_save_successes, { min: 0, max: 3 });

        deathSuccess.dataset.legacyField = 'deathSuccess';
        const deathFailure = numberInput(legacy.death_save_failures, { min: 0, max: 3 });

        deathFailure.dataset.legacyField = 'deathFailure';

        const conditions = element('input');

        conditions.type = 'text';
        conditions.value = formatConditions(legacy.conditions);
        conditions.placeholder = 'Через запятую';
        conditions.dataset.legacyField = 'conditionsText';

        form.append(
            field('Текущие хиты', hpCurrent),
            field('Временные хиты', hpTemp),
            field('Успешные спасброски', deathSuccess),
            field('Провальные спасброски', deathFailure),
            field('Состояния', conditions)
        );

        const message = element('p', '', 'catalog__message');

        message.hidden = true;
        message.dataset.sheetLegacyMessage = '1';
        form.append(message);

        const actions = element('div', '', 'catalog__form-actions');
        const save = element('button', 'Сохранить боевые поля', 'btn btn-primary');

        save.type = 'submit';
        actions.append(save);
        form.append(actions);

        form.addEventListener('submit', async (event) => {
            event.preventDefault();
            await submitLegacy(form, message);
        }, { signal });

        panel.append(form);
        return panel;
    }

    async function submitLegacy(form, message) {
        const values = {};

        for (const input of form.querySelectorAll('[data-legacy-field]')) {
            values[input.dataset.legacyField] = input.value;
        }

        let body;

        try {
            body = buildLegacyUpdate(selected.revision, values);
        } catch (error) {
            message.hidden = false;
            message.textContent = error.message;
            message.classList.add('catalog__message--error');
            return;
        }

        try {
            const updated = await requestCatalog(
                `/characters/sheets/${encodeURIComponent(selected.summary.id)}`,
                'PATCH',
                body
            );

            selected.legacy = updated;

            applyRevision(updated.revision);

            message.hidden = false;
            message.textContent = 'Боевые поля сохранены.';
            message.classList.remove('catalog__message--error');
            showNotice('Боевые поля сохранены', 'success');
        } catch (error) {
            message.hidden = false;
            message.textContent = error instanceof Error ? error.message : 'Не удалось сохранить боевые поля.';
            message.classList.add('catalog__message--error');
            fail(error);
        }
    }

    function renderSpellSlotsSection() {
        const panel = element('section', '', 'catalog__panel');

        panel.append(element('h3', 'Ячейки заклинаний'));

        const slots = selected.legacy?.spell_slots_json ?? {};
        const form = element('form', '', 'catalog__form');

        form.dataset.sheetSlotsForm = '1';

        const levels = Object.keys(slots);

        if (!levels.length) {
            form.append(element('p', 'Ячейки заклинаний не заданы.', 'catalog__card-text'));
            panel.append(form);
            return panel;
        }

        const inputs = [];

        for (const level of levels) {
            const bySlot = slots[level] ?? {};

            for (const [slotLevel, count] of Object.entries(bySlot)) {
                const input = numberInput(count, { min: 0 });

                input.dataset.slotLevel = `${level}:${slotLevel}`;
                inputs.push(input);
                form.append(field(`Уровень ${level}, ячейка ${slotLevel}`, input));
            }
        }

        const message = element('p', '', 'catalog__message');

        message.hidden = true;
        form.append(message);

        const actions = element('div', '', 'catalog__form-actions');
        const save = element('button', 'Сохранить ячейки', 'btn btn-primary');

        save.type = 'submit';
        actions.append(save);
        form.append(actions);

        form.addEventListener('submit', async (event) => {
            event.preventDefault();

            const flat = {};

            for (const input of inputs) {
                const [level, slotLevel] = input.dataset.slotLevel.split(':');

                flat[level] ??= {};
                flat[level][slotLevel] = input.value;
            }

            try {
                const body = buildSpellSlotsPayload(selected.revision, flat);
                const updated = await requestCatalog(
                    `/characters/sheets/${encodeURIComponent(selected.summary.id)}/spell-slots`,
                    'PATCH',
                    body
                );

                selected.legacy = updated;

                applyRevision(updated.revision);

                message.hidden = false;
                message.textContent = 'Ячейки сохранены.';
                message.classList.remove('catalog__message--error');
                showNotice('Ячейки заклинаний сохранены', 'success');
            } catch (error) {
                message.hidden = false;
                message.textContent = error instanceof Error ? error.message : 'Не удалось сохранить ячейки.';
                message.classList.add('catalog__message--error');
                fail(error);
            }
        }, { signal });

        panel.append(form);
        return panel;
    }

    // ─── Заклинания ──────────────────────────────────────────

    function renderSpellsSection() {
        const panel = element('section', '', 'catalog__panel');

        panel.append(element('h3', 'Заклинания'));

        panel.append(renderSpellAddForm());

        const listWrap = element('ul', '', 'catalog__people sheet-editor__spell-list');

        listWrap.dataset.sheetSpellList = '1';
        panel.append(listWrap);
        renderSpellList(listWrap);

        return panel;
    }

    function renderSpellAddForm() {
        const form = element('form', '', 'catalog__form sheet-editor__add-form');

        form.dataset.sheetSpellAdd = '1';

        const select = element('select');

        select.dataset.sheetSpellSelect = '1';
        select.append(element('option', 'Загрузка справочника…'));

        const known = checkbox('Известно', true);
        const prepared = checkbox('Подготовлено', false);

        const submit = element('button', 'Добавить', 'btn btn-primary');

        submit.type = 'submit';

        form.append(
            field('Заклинание', select),
            known.wrap,
            prepared.wrap
        );

        const actions = element('div', '', 'catalog__form-actions');

        actions.append(submit);
        form.append(actions);

        const message = element('p', '', 'catalog__message');

        message.hidden = true;
        form.append(message);

        fillSpellSelect(select);

        form.addEventListener('submit', async (event) => {
            event.preventDefault();
            await addSpell(select.value, known.input.checked, prepared.input.checked, message);
        }, { signal });

        return form;
    }

    function fillSpellSelect(select) {
        select.replaceChildren();

        if (!selected.spellCatalog.length) {
            select.append(element('option', 'Справочник заклинаний пуст или недоступен'));
            select.disabled = true;
            return;
        }

        select.disabled = false;

        for (const spell of selected.spellCatalog) {
            const label = spell.level ? `${spell.name} (ур. ${spell.level})` : spell.name;
            const option = element('option', label);

            option.value = spell.id;
            select.append(option);
        }
    }

    async function addSpell(spellId, isKnown, isPrepared, message) {
        if (!spellId) return;

        try {
            await requestCatalog(`/characters/sheets/${encodeURIComponent(selected.summary.id)}/spells`, 'POST', {
                spell_id: spellId,
                is_known: isKnown,
                is_prepared: isPrepared
            });

            await reloadContent();
            message.hidden = true;
            showNotice('Заклинание добавлено', 'success');
        } catch (error) {
            message.hidden = false;
            message.textContent = error instanceof Error ? error.message : 'Не удалось добавить заклинание.';
            message.classList.add('catalog__message--error');
            fail(error);
        }
    }

    function renderSpellList(container) {
        container.replaceChildren();

        if (!selected.spells.length) {
            container.append(element('li', 'Заклинаний нет.', 'catalog__empty'));
            return;
        }

        for (const link of selected.spells) {
            container.append(renderSpellRow(link));
        }
    }

    function renderSpellRow(link) {
        const row = element('li', '', 'catalog__person');
        const identity = element('div', '', 'catalog__person-identity');

        identity.append(element('span', nameFor(selected.spellNames, link.spell_id), 'catalog__person-name'));

        if (link.is_known) identity.append(badge('известно', 'public'));
        if (link.is_prepared) identity.append(badge('подготовлено', 'public'));

        row.append(identity);

        const actions = element('div', '', 'catalog__person-actions');
        const knownToggle = checkbox('Известно', link.is_known);
        const preparedToggle = checkbox('Подготовлено', link.is_prepared);

        knownToggle.input.addEventListener('change', () => {
            updateSpell(link, { is_known: knownToggle.input.checked });
        }, { signal });

        preparedToggle.input.addEventListener('change', () => {
            updateSpell(link, { is_prepared: preparedToggle.input.checked });
        }, { signal });

        actions.append(knownToggle.wrap, preparedToggle.wrap);
        actions.append(actionButton('Убрать', 'btn btn-danger btn-sm', () => removeSpell(link)));
        row.append(actions);

        return row;
    }

    async function updateSpell(link, changes) {
        try {
            await requestCatalog(
                `/characters/sheets/${encodeURIComponent(selected.summary.id)}/spells/${encodeURIComponent(link.id)}`,
                'PATCH',
                changes
            );

            await reloadContent();
        } catch (error) {
            fail(error);
            await reloadContent();
        }
    }

    async function removeSpell(link) {
        if (!window.confirm('Убрать заклинание с листа?')) return;

        try {
            await requestCatalog(
                `/characters/sheets/${encodeURIComponent(selected.summary.id)}/spells/${encodeURIComponent(link.id)}`,
                'DELETE'
            );

            await reloadContent();
            showNotice('Заклинание убрано', 'success');
        } catch (error) {
            fail(error);
        }
    }

    // ─── Инвентарь ───────────────────────────────────────────

    function renderInventorySection() {
        const panel = element('section', '', 'catalog__panel');

        panel.append(element('h3', 'Инвентарь'));

        panel.append(renderItemAddForm());

        const listWrap = element('ul', '', 'catalog__people sheet-editor__item-list');

        listWrap.dataset.sheetItemList = '1';
        panel.append(listWrap);
        renderItemList(listWrap);

        return panel;
    }

    function renderItemAddForm() {
        const form = element('form', '', 'catalog__form sheet-editor__add-form');

        form.dataset.sheetItemAdd = '1';

        const select = element('select');

        select.dataset.sheetItemSelect = '1';
        select.append(element('option', 'Загрузка справочника…'));

        const quantity = numberInput(1, { min: 1 });

        quantity.dataset.itemQuantity = '1';

        const customName = element('input');

        customName.type = 'text';
        customName.maxLength = 255;
        customName.placeholder = 'Необязательно';
        customName.dataset.itemCustomName = '1';

        const submit = element('button', 'Добавить', 'btn btn-primary');

        submit.type = 'submit';

        form.append(
            field('Предмет', select),
            field('Количество', quantity),
            field('Своё название', customName)
        );

        const actions = element('div', '', 'catalog__form-actions');

        actions.append(submit);
        form.append(actions);

        const message = element('p', '', 'catalog__message');

        message.hidden = true;
        form.append(message);

        fillItemSelect(select);

        form.addEventListener('submit', async (event) => {
            event.preventDefault();

            try {
                const body = buildInventoryAddPayload(select.value, quantity.value, customName.value);

                await requestCatalog(`/characters/sheets/${encodeURIComponent(selected.summary.id)}/inventory`, 'POST', body);

                customName.value = '';
                quantity.value = '1';
                await reloadContent();
                message.hidden = true;
                showNotice('Предмет добавлен', 'success');
            } catch (error) {
                message.hidden = false;
                message.textContent = error instanceof Error ? error.message : 'Не удалось добавить предмет.';
                message.classList.add('catalog__message--error');
                fail(error);
            }
        }, { signal });

        return form;
    }

    function fillItemSelect(select) {
        select.replaceChildren();

        if (!selected.itemCatalog.length) {
            select.append(element('option', 'Справочник предметов пуст или недоступен'));
            select.disabled = true;
            return;
        }

        select.disabled = false;

        for (const item of selected.itemCatalog) {
            const option = element('option', item.name || item.slug || 'Без названия');

            option.value = item.id;
            select.append(option);
        }
    }

    function renderItemList(container) {
        container.replaceChildren();

        if (!selected.inventory.length) {
            container.append(element('li', 'Инвентарь пуст.', 'catalog__empty'));
            return;
        }

        for (const item of selected.inventory) {
            container.append(renderItemRow(item));
        }
    }

    function renderItemRow(item) {
        const row = element('li', '', 'catalog__person sheet-editor__item');
        const identity = element('div', '', 'catalog__person-identity');

        identity.append(element('span', item.custom_name || nameFor(selected.itemNames, item.item_id), 'catalog__person-name'));
        identity.append(badge(`×${item.quantity}`));

        if (item.is_equipped) identity.append(badge('экипировано', 'public'));
        if (item.is_attuned) identity.append(badge('настройка', 'public'));

        row.append(identity);

        const actions = element('div', '', 'catalog__person-actions');

        const quantity = numberInput(item.quantity, { min: 1 });

        quantity.dataset.itemField = 'quantity';
        const equipped = checkbox('Экип.', item.is_equipped);
        const attuned = checkbox('Настройка', item.is_attuned);

        const save = actionButton('Сохранить', 'btn btn-outline-primary btn-sm', async () => {
            try {
                const body = buildInventoryUpdatePayload({
                    quantity: quantity.value,
                    isAttuned: attuned.input.checked,
                    isEquipped: equipped.input.checked
                });

                await requestCatalog(
                    `/characters/sheets/${encodeURIComponent(selected.summary.id)}/inventory/${encodeURIComponent(item.item_id)}`,
                    'PATCH',
                    body
                );

                await reloadContent();
                showNotice('Предмет обновлён', 'success');
            } catch (error) {
                fail(error);
            }
        });

        actions.append(
            field('Кол-во', quantity),
            equipped.wrap,
            attuned.wrap,
            save,
            actionButton('Убрать', 'btn btn-danger btn-sm', () => removeItem(item))
        );
        row.append(actions);

        return row;
    }

    async function removeItem(item) {
        if (!window.confirm('Убрать предмет из инвентаря?')) return;

        try {
            await requestCatalog(
                `/characters/sheets/${encodeURIComponent(selected.summary.id)}/inventory/${encodeURIComponent(item.item_id)}`,
                'DELETE'
            );

            await reloadContent();
            showNotice('Предмет убран', 'success');
        } catch (error) {
            fail(error);
        }
    }

    async function reloadContent() {
        if (!selected) return;

        try {
            const [spells, inventory] = await Promise.all([
                requestCatalog(`/characters/sheets/${encodeURIComponent(selected.summary.id)}/spells`),
                requestCatalog(`/characters/sheets/${encodeURIComponent(selected.summary.id)}/inventory`)
            ]);

            selected.spells = Array.isArray(spells) ? spells : [];
            selected.inventory = Array.isArray(inventory) ? inventory : [];

            await refreshRevision();

            const spellList = card.querySelector('[data-sheet-spell-list]');
            const itemList = card.querySelector('[data-sheet-item-list]');

            if (spellList) renderSpellList(spellList);
            if (itemList) renderItemList(itemList);

            // Список листов тоже показывает ревизию — обновим её.
            const index = sheets.findIndex((sheet) => sheet.id === selected.summary.id);

            if (index !== -1) sheets[index].revision = selected.revision;
            renderList();
        } catch (error) {
            fail(error);
        }
    }

    moreButton.addEventListener('click', loadMore, { signal });

    loadSheets();
}