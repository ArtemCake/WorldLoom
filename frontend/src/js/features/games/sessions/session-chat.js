// frontend/src/js/features/games/sessions/session-chat.js

import { gameStateApi } from './../game-state-api.js';
import { messageShower } from '../../../shared/ui/message-box.js';

const initializedRoots = new WeakSet();
const HISTORY_LIMIT = 100;
const MAX_RECENT = 200;

function errorText(error) {
    return error instanceof Error ? error.message : 'Не удалось выполнить операцию.';
}

// ------------------------------------------------------------------ //
//  Валидация данных с сервера
// ------------------------------------------------------------------ //

function validateChannel(channel) {
    if (!channel || typeof channel.id !== 'string'
        || typeof channel.name !== 'string' || !channel.name.trim()) {
        throw new Error('Сервер вернул неподдерживаемый канал.');
    }

    return {
        id: channel.id,
        name: channel.name,
        chatType: channel.chat_type,
        isGlobal: channel.is_global === true,
    };
}

function validateMessage(message) {
    if (!message || typeof message.id !== 'string'
        || typeof message.content !== 'string') {
        throw new Error('Сервер вернул неподдерживаемое сообщение.');
    }

    const senderId = message.sender_id ?? null;
    const npcId = message.npc_id ?? null;
    const diceRollId = message.dice_roll_id ?? null;
    const editedAt = typeof message.edited_at === 'string' ? message.edited_at : null;
    const deleted = message.deleted_for_players === true;
    const deletionKind = message.deletion_kind === 'author' || message.deletion_kind === 'moderation'
        ? message.deletion_kind
        : null;
    const deletedById = message.deleted_by_id ?? null;

    return {
        id: message.id,
        senderId,
        npcId,
        content: message.content,
        diceRollId,
        editedAt,
        deleted,
        deletionKind,
        deletedById,
        createdAt: typeof message.created_at === 'string' ? message.created_at : null,
    };
}

// ------------------------------------------------------------------ //
//  Рендеринг
// ------------------------------------------------------------------ //

function formatTime(timestamp) {
    if (!timestamp) return '';

    const date = new Date(timestamp);

    if (!Number.isFinite(date.getTime())) return '';

    return date.toLocaleString('ru-RU');
}

function renderChannels(select, channels, selectedId) {
    select.innerHTML = '';
    const defaultOption = document.createElement('option');
    defaultOption.value = '';
    defaultOption.textContent = 'Выберите канал';
    select.append(defaultOption);

    for (const ch of channels) {
        const option = document.createElement('option');
        option.value = ch.id;
        option.textContent = ch.name;
        if (ch.id === selectedId) option.selected = true;
        select.append(option);
    }
}

function renderMessages(list, empty, messages, canRollback = false) {
    const fragment = document.createDocumentFragment();

    for (const msg of messages) {
        const item = document.createElement('li');
        item.className = 'session-chat__entry';
        if (msg.deleted) item.classList.add('session-chat__entry--deleted');

        const header = document.createElement('div');
        header.className = 'session-chat__entry-header';

        const sender = document.createElement('strong');
        if (msg.npcId) {
            sender.textContent = 'NPC';
        } else if (msg.senderId) {
            sender.textContent = 'Игрок ' + msg.senderId.slice(0, 4);
        } else {
            sender.textContent = 'Неизвестный';
        }

        const time = document.createElement('time');
        time.className = 'session-chat__hint';
        time.dateTime = msg.createdAt || '';
        time.textContent = formatTime(msg.createdAt);

        const editHint = document.createElement('small');
        editHint.className = 'session-chat__hint';
        editHint.textContent = msg.editedAt ? ' (изменено)' : '';

        header.append(sender, time, editHint);

        const body = document.createElement('p');
        body.className = 'session-chat__body';
        body.textContent = msg.content;

        item.append(header, body);

        // Отображение удалённых сообщений с указанием вида удаления.
        if (msg.deleted) {
            const deleteInfo = document.createElement('small');
            deleteInfo.className = 'session-chat__hint session-chat__delete-info';

            if (msg.deletionKind === 'author') {
                deleteInfo.textContent = 'Сообщение удалено автором';
            } else if (msg.deletionKind === 'moderation') {
                deleteInfo.textContent = 'Сообщение удалено мастером (модерация)';
            } else {
                deleteInfo.textContent = 'Сообщение удалено';
            }

            item.append(deleteInfo);
        }

        // Откат доступен мастеру открытой сессии: якорь — выбранное действие.
        if (canRollback) {
            const rollback = document.createElement('button');
            rollback.type = 'button';
            rollback.className = 'btn btn-outline-danger session-chat__rollback';
            rollback.dataset.rollbackMessageId = msg.id;
            rollback.textContent = 'Откатить до этого действия';
            item.append(rollback);
        }

        fragment.append(item);
    }

    list.replaceChildren(fragment);
    empty.hidden = messages.length !== 0;
}

// ------------------------------------------------------------------ //
//  Инициализация
// ------------------------------------------------------------------ //

function initPanel(root) {
    if (initializedRoots.has(root)) return;

    const sessionId = root.dataset.sessionId;
    const select = root.querySelector('[data-session-chat-select]');
    const createForm = root.querySelector('[data-session-chat-create-form]');
    const deleteChannelBtn = root.querySelector('[data-session-chat-delete-channel]');
    const refresh = root.querySelector('[data-session-chat-refresh]');
    const messageEl = root.querySelector('[data-session-chat-message]');
    const list = root.querySelector('[data-session-chat-list]');
    const empty = root.querySelector('[data-session-chat-empty]');
    const form = root.querySelector('[data-session-chat-form]');
    const fieldset = form?.querySelector('fieldset');
    const textarea = form?.querySelector('[name="content"]');
    const canPost = root.dataset.sessionActive === 'true';
    const isMaster = root.dataset.isMaster === 'true';
    const canRollback = isMaster && canPost;

    if (!sessionId || !select || !refresh || !messageEl || !list || !empty || !form || !fieldset || !textarea) return;

    initializedRoots.add(root);

    let channels = [];
    let selectedChannelId = '';
    let messages = [];
    let busy = false;
    let offset = 0;

    const showMessage = messageShower(messageEl);

    function setBusy(value) {
        busy = value;
        refresh.disabled = value;
        select.disabled = value;
        fieldset.disabled = value || !canPost;
        root.setAttribute('aria-busy', String(value));
    }

    function clearCompose() {
        textarea.value = '';
        textarea.focus();
    }

    async function loadChannels() {
        if (busy) return;

        setBusy(true);
        try {
            const data = await gameStateApi.listChats(sessionId);

            if (!root.isConnected) return;

            if (!Array.isArray(data)) {
                throw new Error('Сервер вернул неподдерживаемый список каналов.');
            }

            channels = data.map((ch) => validateChannel(ch));
            renderChannels(select, channels, selectedChannelId);

            if (channels.length > 0 && !selectedChannelId) {
                selectedChannelId = channels[0].id;
                select.value = selectedChannelId;
                await loadMessages();
            }
        } catch (error) {
            if (!root.isConnected) return;
            showMessage('Каналы не обновлены. ' + errorText(error), true);
        } finally {
            setBusy(false);
        }
    }

    async function loadMessages() {
        if (!selectedChannelId) return;

        offset = 0;
        setBusy(true);
        showMessage('');

        try {
            const data = await gameStateApi.listMessages(sessionId, selectedChannelId, { limit: HISTORY_LIMIT });

            if (!root.isConnected) return;

            if (!Array.isArray(data)) {
                throw new Error('Сервер вернул неподдерживаемый список сообщений.');
            }

            const valid = data.map((msg) => validateMessage(msg));
            messages = valid;
            renderMessages(list, empty, messages, canRollback);
        } catch (error) {
            if (!root.isConnected) return;
            showMessage('Сообщения не загружены. ' + errorText(error), true);
        } finally {
            setBusy(false);
        }
    }

    // Выбор канала
    select.addEventListener('change', () => {
        selectedChannelId = select.value;
        if (selectedChannelId) {
            void loadMessages();
        }
    });

    // Создание канала
    if (createForm) {
        createForm.addEventListener('submit', async (event) => {
            event.preventDefault();

            if (busy || !canPost || !createForm.reportValidity()) return;

            const formData = new FormData(createForm);
            const name = String(formData.get('name') || '').trim();
            const chatType = String(formData.get('chat_type') || 'global');

            if (!name || name.length > 100) {
                showMessage('Введите название канала от 1 до 100 символов.', true);
                return;
            }

            setBusy(true);
            showMessage('');

            try {
                const data = await gameStateApi.createChat(sessionId, { name, chat_type: chatType, is_global: chatType === 'global' });

                if (!root.isConnected) return;

                const channel = validateChannel(data);
                channels.push(channel);
                renderChannels(select, channels, channel.id);
                selectedChannelId = channel.id;
                showMessage('Канал "' + name + '" создан.');
            } catch (error) {
                if (!root.isConnected) return;
                showMessage('Канал не создан. ' + errorText(error), true);
            } finally {
                setBusy(false);
            }
        });
    }

    // Удаление канала
    if (deleteChannelBtn) {
        deleteChannelBtn.addEventListener('click', async () => {
            if (!selectedChannelId || busy) return;

            const channel = channels.find((ch) => ch.id === selectedChannelId);
            if (!channel) return;

            if (!confirm('Удалить канал "' + channel.name + '" и все его сообщения?')) return;

            setBusy(true);
            showMessage('');

            try {
                await gameStateApi.deleteChat(sessionId, selectedChannelId);

                if (!root.isConnected) return;

                channels = channels.filter((ch) => ch.id !== selectedChannelId);
                selectedChannelId = '';

                if (channels.length > 0) {
                    selectedChannelId = channels[0].id;
                    select.value = selectedChannelId;
                    await loadMessages();
                } else {
                    renderChannels(select, channels, '');
                    list.replaceChildren();
                    empty.hidden = true;
                }

                showMessage('Канал "' + channel.name + '" удалён.');
            } catch (error) {
                if (!root.isConnected) return;
                showMessage('Канал не удалён. ' + errorText(error), true);
            } finally {
                setBusy(false);
            }
        });
    }

    // Отправка сообщения
    form.addEventListener('submit', async (event) => {
        event.preventDefault();

        if (busy || !canPost || !selectedChannelId || !form.reportValidity()) return;

        const formData = new FormData(form);
        const content = String(formData.get('content') || '').trim();

        if (!content || content.length > 10000) {
            showMessage('Введите сообщение от 1 до 10000 символов.', true);
            return;
        }

        setBusy(true);
        showMessage('');

        try {
            const data = await gameStateApi.postMessage(sessionId, selectedChannelId, {
                content,
                is_from_npc: false,
            });

            if (!root.isConnected) return;

            const msg = validateMessage(data);
            messages = [msg, ...messages].slice(0, MAX_RECENT);
            renderMessages(list, empty, messages, canRollback);
            showMessage('Сообщение отправлено.');
            clearCompose();
        } catch (error) {
            if (!root.isConnected) return;
            showMessage('Сообщение не отправлено. ' + errorText(error), true);
        } finally {
            setBusy(false);
        }
    });

    // Откат сессии до выбранного действия
    list.addEventListener('click', async (event) => {
        const target = event.target instanceof Element
            ? event.target.closest('[data-rollback-message-id]')
            : null;
        if (!target || !canRollback || busy) return;

        const messageId = target.dataset.rollbackMessageId;
        if (!messageId) return;

        const confirmed = confirm(
            'Откатить сессию до выбранного действия? Игровые реплики после него будут удалены. '
            + 'Действие необратимо.'
        );
        if (!confirmed) return;

        setBusy(true);
        showMessage('');

        try {
            await gameStateApi.rollbackSession(sessionId, { before_message_id: messageId });

            if (!root.isConnected) return;

            showMessage('Сессия откатана.');
            await loadMessages();
        } catch (error) {
            if (!root.isConnected) return;
            showMessage('Откат не выполнен. ' + errorText(error), true);
        } finally {
            setBusy(false);
        }
    });

    // Обновить
    refresh.addEventListener('click', () => {
        void loadChannels();
    });

    // Realtime: сообщения других участников приходят по SSE-потоку игры.
    // Панель добавляет сообщение только открытого канала и пропускает
    // дубликаты (своё сообщение уже добавлено отправкой) и загрузку.
    document.addEventListener('worldloom:chat-message', (event) => {
        if (!root.isConnected) return;

        const payload = event.detail;
        if (!payload || payload.chat_id !== selectedChannelId) return;

        // Во время загрузки сервер вернёт свежие сообщения вместе с этим.
        if (busy) return;

        const raw = payload.message;
        if (!raw || typeof raw.id !== 'string' || messages.some((msg) => msg.id === raw.id)) return;

        let msg;
        try {
            msg = validateMessage(raw);
        } catch {
            return;
        }

        messages = [msg, ...messages].slice(0, MAX_RECENT);
        renderMessages(list, empty, messages, canRollback);
    });

    setBusy(false);
    void loadChannels();
}

export function initSessionChat() {
    document.querySelectorAll('[data-session-chat]').forEach(initPanel);
}
