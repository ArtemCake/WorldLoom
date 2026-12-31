// frontend/src/js/features/media/media-page.js

// Страница «Медиа»: загрузка изображений, список своих и публичных ассетов,
// удаление загруженного и чтение заданий AI-генерации. JSON-чтения идут
// через requestCatalog; загрузка файла — multipart через sessionClient
// (он сам подставляет защитный токен и повторяет чтение после refresh).

import { requestCatalog } from '../catalog/api.js';
import { sessionClient, SessionRefreshError } from '../../shared/http/session-client.js';
import { element } from '../../shared/dom/elements.js';
import { showNotice } from '../../shared/ui/notifications.js';
import {
    aiJobErrorText,
    aiJobProgressText,
    aiJobStatusLabel,
    canDeleteAsset,
    formatDateTime,
    formatDimensions,
    formatFileSize,
    validateUploadFile
} from './media-values.js';

const initializedRoots = new WeakSet();
const PAGE_SIZE = 50;

export function initMediaPage() {
    for (const root of document.querySelectorAll('[data-media-page]')) {
        mountMediaPage(root);
    }
}

function mountMediaPage(root) {
    if (initializedRoots.has(root)) return;

    const currentUser = root.dataset.currentUser || '';
    const maxBytes = Number(root.dataset.mediaMaxBytes) || 0;

    const message = root.querySelector('[data-media-message]');
    const login = root.querySelector('[data-media-login]');
    const content = root.querySelector('[data-media-content]');
    const uploadForm = root.querySelector('[data-media-upload-form]');
    const fileInput = root.querySelector('[data-media-file]');
    const aiPromptInput = root.querySelector('[data-media-ai-prompt]');
    const publicBox = root.querySelector('[data-media-public]');
    const uploadButton = root.querySelector('[data-media-upload]');
    const uploadMessage = root.querySelector('[data-media-upload-message]');
    const list = root.querySelector('[data-media-list]');
    const moreButton = root.querySelector('[data-media-more]');
    const aiJobsList = root.querySelector('[data-media-ai-jobs]');
    const aiMoreButton = root.querySelector('[data-media-ai-more]');

    if (!message || !login || !content || !uploadForm || !fileInput || !aiPromptInput || !publicBox
        || !uploadButton || !uploadMessage || !list || !moreButton || !aiJobsList || !aiMoreButton) return;

    initializedRoots.add(root);

    const { signal } = new AbortController();

    let assets = [];
    let assetsOffset = null;
    let aiJobs = [];
    let aiJobsOffset = null;
    let busy = false;

    function setMessage(text, isError = false) {
        message.textContent = text;
        message.classList.toggle('catalog__message--error', isError);
    }

    function setUploadMessage(text, isError = false) {
        uploadMessage.hidden = !text;
        uploadMessage.textContent = text || '';
        uploadMessage.classList.toggle('catalog__message--error', isError);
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

    function badge(text, modifier = '') {
        const node = element('span', text, 'catalog__badge');

        if (modifier) node.classList.add(`catalog__badge--${modifier}`);

        return node;
    }

    function empty(container, text) {
        container.replaceChildren(element('li', text, 'catalog__empty'));
    }

    function actionButton(label, className, handler) {
        const node = element('button', label, className);

        node.type = 'button';
        node.addEventListener('click', handler, { signal });

        return node;
    }

    function renderAssets() {
        list.replaceChildren();

        if (!assets.length) {
            list.append(element('p', 'Ассетов пока нет. Загрузите первое изображение.', 'catalog__empty'));
            moreButton.hidden = true;
            return;
        }

        for (const asset of assets) {
            list.append(assetCard(asset));
        }

        moreButton.hidden = assetsOffset === null;
    }

    function assetCard(asset) {
        const card = element('article', '', 'media-card');
        const head = element('div', '', 'media-card__head');

        head.append(element('h3', asset.original_filename || 'Без имени', 'media-card__name'));
        head.append(badge(asset.is_public ? 'Публичный' : 'Личный', asset.is_public ? 'public' : 'private'));
        card.append(head);

        if (asset.file_url) {
            const thumb = element('img', '', 'media-card__thumb');

            thumb.src = asset.file_url;
            thumb.alt = asset.original_filename || 'Изображение';
            thumb.loading = 'lazy';
            card.append(thumb);
        }

        const facts = element('dl', '', 'catalog__facts');

        const addFact = (label, value) => {
            if (!value) return;

            const row = element('div', '', 'catalog__fact');

            row.append(element('dt', label), element('dd', value));
            facts.append(row);
        };

        addFact('Тип', asset.mime_type);
        addFact('Размер', formatFileSize(asset.file_size_bytes));
        addFact('Стороны', formatDimensions(asset.width_px, asset.height_px));
        addFact('Загружен', formatDateTime(asset.created_at));

        if (facts.childElementCount) card.append(facts);

        const actions = element('div', '', 'media-card__actions');

        if (asset.file_url) {
            const open = element('a', 'Открыть файл', 'btn btn-outline-primary btn-sm');

            open.href = asset.file_url;
            open.target = '_blank';
            open.rel = 'noopener';
            actions.append(open);
        }

        if (canDeleteAsset(asset, currentUser)) {
            actions.append(actionButton('Удалить', 'btn btn-danger btn-sm', () => deleteAsset(asset)));
        }

        card.append(actions);
        return card;
    }

    function renderAiJobs() {
        aiJobsList.replaceChildren();

        if (!aiJobs.length) {
            empty(aiJobsList, 'Заданий AI-генерации нет.');
            aiMoreButton.hidden = true;
            return;
        }

        for (const job of aiJobs) {
            const row = element('li', '', 'catalog__person');
            const identity = element('div', '', 'media-job');

            const title = element('div', '', 'media-job__title');

            title.append(element('span', job.model_used || 'Модель', 'media-job__model'));
            title.append(badge(aiJobStatusLabel(job.status), job.status === 'failed' || job.status === 'error' ? 'private' : 'public'));

            const progress = aiJobProgressText(job);

            if (progress) title.append(badge(`Прогресс ${progress}`));

            identity.append(title);
            identity.append(element('p', job.prompt || 'Без описания', 'media-job__prompt'));

            const created = formatDateTime(job.created_at);

            if (created) identity.append(element('p', `Создано ${created}`, 'media-job__meta'));

            if (job.status === 'failed' || job.status === 'error') {
                identity.append(element('p', aiJobErrorText(job), 'media-job__error'));
            }

            row.append(identity);
            aiJobsList.append(row);
        }

        aiMoreButton.hidden = aiJobsOffset === null;
    }

    async function loadAssets(offset = 0, append = false) {
        if (busy) return;

        busy = true;
        setMessage('Загрузка…');

        try {
            const page = await requestCatalog(`/media/assets?limit=${PAGE_SIZE}&offset=${offset}`);
            const items = Array.isArray(page) ? page : [];

            assets = append ? assets.concat(items) : items;
            assetsOffset = items.length === PAGE_SIZE ? offset + items.length : null;
            renderAssets();
            content.hidden = false;
            setMessage('Данные обновлены.');
        } catch (error) {
            fail(error);
        } finally {
            busy = false;
        }
    }

    async function loadAiJobs(offset = 0, append = false) {
        try {
            const page = await requestCatalog(`/media/ai-jobs?limit=${PAGE_SIZE}&offset=${offset}`);
            const items = Array.isArray(page) ? page : [];

            aiJobs = append ? aiJobs.concat(items) : items;
            aiJobsOffset = items.length === PAGE_SIZE ? offset + items.length : null;
            renderAiJobs();
        } catch (error) {
            // Пустая очередь — нормальное состояние; показываем ошибку только
            // для настоящих сбоев, не для 404 на отсутствующие задания.
            if (error?.status !== 404) fail(error);
        }
    }

    async function loadPage() {
        if (busy) return;

        busy = true;

        try {
            await Promise.all([loadAssets(0), loadAiJobs(0)]);
        } finally {
            busy = false;
        }
    }

    async function uploadAsset(file, isPublic, aiPrompt) {
        const form = new FormData();

        form.append('file', file);
        form.append('is_public', String(isPublic));

        if (aiPrompt) form.append('ai_prompt', aiPrompt);

        let response;

        try {
            response = await sessionClient.sessionFetch('/media/assets', {
                method: 'POST',
                headers: { Accept: 'application/json' },
                body: form
            });
        } catch (error) {
            if (error instanceof SessionRefreshError) {
                throw Object.assign(new Error(error.message), { status: error.status });
            }

            throw new Error('Ответ сервера не получен. Загрузка могла пройти — обновите список ассетов.');
        }

        let data = null;

        try {
            data = await response.json();
        } catch {
            data = null;
        }

        if (!response.ok) {
            const detail = typeof data?.detail === 'string' ? data.detail : '';
            const fallback = response.status === 413
                ? 'Файл превышает допустимый размер.'
                : response.status === 401
                    ? 'Сессия завершена. Войдите в аккаунт снова.'
                    : `Не удалось загрузить файл (${response.status}).`;

            throw Object.assign(new Error(detail || fallback), { status: response.status });
        }

        return data;
    }

    async function submitUpload() {
        const file = validateUploadFile(fileInput.files?.[0], maxBytes);
        const aiPrompt = String(aiPromptInput.value ?? '').trim();

        const asset = await uploadAsset(file, publicBox.checked, aiPrompt || null);

        uploadForm.reset();
        setUploadMessage('');
        showNotice('Изображение загружено', 'success');

        await Promise.all([loadAssets(0), loadAiJobs(0)]);

        return asset;
    }

    async function deleteAsset(asset) {
        if (!window.confirm(`Удалить «${asset.original_filename || 'изображение'}»? Файл исчезнет из всех мест использования.`)) return;

        try {
            await requestCatalog(`/media/assets/${encodeURIComponent(asset.id)}`, 'DELETE');

            assets = assets.filter((item) => item.id !== asset.id);
            renderAssets();
            showNotice('Ассет удалён', 'success');
        } catch (error) {
            fail(error);
        }
    }

    uploadForm.addEventListener('submit', async (event) => {
        event.preventDefault();

        uploadButton.disabled = true;
        setUploadMessage('Загрузка…');

        try {
            await submitUpload();
        } catch (error) {
            setUploadMessage(error instanceof Error ? error.message : 'Не удалось загрузить файл.', true);

            if (error?.status === 401) fail(error);
            else showNotice(error instanceof Error ? error.message : 'Не удалось загрузить файл.', 'error');
        } finally {
            uploadButton.disabled = false;
        }
    }, { signal });

    moreButton.addEventListener('click', () => {
        if (assetsOffset !== null) loadAssets(assetsOffset, true);
    }, { signal });

    aiMoreButton.addEventListener('click', () => {
        if (aiJobsOffset !== null) loadAiJobs(aiJobsOffset, true);
    }, { signal });

    if (!currentUser) {
        setMessage('Войдите, чтобы работать с медиатекой.');
        showLogin();
        return;
    }

    loadPage();
}