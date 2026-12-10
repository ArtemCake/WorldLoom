// frontend/src/js/features/catalog/friends-page.js

import { requestCatalog } from './api.js';
import { element } from '../../shared/dom/elements.js';
import { showNotice } from '../../shared/ui/notifications.js';

const initializedRoots = new WeakSet();

export function initCatalogFriends() {
    for (const root of document.querySelectorAll('[data-catalog-friends]')) {
        mountFriends(root);
    }
}

function mountFriends(root) {
    if (initializedRoots.has(root)) return;

    const currentUser = root.dataset.currentUser || '';

    const message = root.querySelector('[data-catalog-message]');
    const login = root.querySelector('[data-catalog-login]');
    const content = root.querySelector('[data-friends-content]');
    const searchInput = root.querySelector('[data-friend-search]');
    const searchRun = root.querySelector('[data-friend-search-run]');
    const candidates = root.querySelector('[data-friend-candidates]');
    const incoming = root.querySelector('[data-friend-incoming]');
    const outgoing = root.querySelector('[data-friend-outgoing]');
    const friendsList = root.querySelector('[data-friend-list]');

    if (!message || !login || !content || !searchInput || !searchRun || !candidates
        || !incoming || !outgoing || !friendsList) return;

    initializedRoots.add(root);

    const { signal } = new AbortController();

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

    function personRow(nickname, avatarUrl, actions) {
        const row = element('li', '', 'catalog__person');
        const identity = element('div', '', 'catalog__person-identity');

        if (avatarUrl) {
            const image = element('img', '', 'catalog__avatar');

            image.src = avatarUrl;
            image.alt = '';
            image.loading = 'lazy';
            identity.append(image);
        }

        identity.append(element('span', nickname || 'Без имени', 'catalog__person-name'));
        row.append(identity);

        if (actions?.length) {
            const group = element('div', '', 'catalog__person-actions');

            for (const action of actions) group.append(action);
            row.append(group);
        }

        return row;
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

    function renderFriends(items) {
        friendsList.replaceChildren();

        if (!items.length) {
            empty(friendsList, 'Друзей пока нет.');
            return;
        }

        for (const friend of items) {
            friendsList.append(personRow(
                friend.nickname,
                friend.avatar_url,
                [actionButton('Удалить', 'btn btn-danger btn-sm', () => removeFriend(friend))]
            ));
        }
    }

    function renderIncoming(items) {
        incoming.replaceChildren();

        if (!items.length) {
            empty(incoming, 'Входящих заявок нет.');
            return;
        }

        for (const request of items) {
            incoming.append(personRow(
                request.from_nickname,
                request.from_avatar_url,
                [
                    actionButton('Принять', 'btn btn-primary btn-sm', () => acceptRequest(request)),
                    actionButton('Отклонить', 'btn btn-outline-primary btn-sm', () => declineRequest(request))
                ]
            ));
        }
    }

    function renderOutgoing(items) {
        outgoing.replaceChildren();

        if (!items.length) {
            empty(outgoing, 'Исходящих заявок нет.');
            return;
        }

        for (const request of items) {
            outgoing.append(personRow(
                request.to_nickname,
                null,
                [actionButton('Отменить', 'btn btn-outline-primary btn-sm', () => cancelRequest(request))]
            ));
        }
    }

    function renderCandidates(items) {
        candidates.replaceChildren();

        if (!items.length) {
            empty(candidates, 'Пользователи не найдены.');
            return;
        }

        for (const candidate of items) {
            candidates.append(personRow(
                candidate.nickname,
                candidate.avatar_url,
                [actionButton('Добавить', 'btn btn-primary btn-sm', () => sendRequest(candidate))]
            ));
        }
    }

    async function refresh() {
        if (busy) return;

        busy = true;
        setMessage('Загрузка…');

        try {
            const [friends, incomingRequests, outgoingRequests] = await Promise.all([
                requestCatalog('/friends/list'),
                requestCatalog('/friends/requests/incoming'),
                requestCatalog('/friends/requests/outgoing')
            ]);

            renderFriends(Array.isArray(friends) ? friends : []);
            renderIncoming(Array.isArray(incomingRequests) ? incomingRequests : []);
            renderOutgoing(Array.isArray(outgoingRequests) ? outgoingRequests : []);
            setMessage('Данные обновлены.');
        } catch (error) {
            fail(error);
        } finally {
            busy = false;
        }
    }

    async function runSearch() {
        const query = searchInput.value.trim();

        if (!query) {
            renderCandidates([]);
            return;
        }

        try {
            const data = await requestCatalog(`/friends/search?q=${encodeURIComponent(query)}`);
            renderCandidates(Array.isArray(data) ? data : []);
        } catch (error) {
            fail(error);
        }
    }

    async function sendRequest(candidate) {
        try {
            await requestCatalog('/friends/requests', 'POST', { friend_user_id: candidate.user_id });
            showNotice('Заявка отправлена', 'success');
            searchInput.value = '';
            renderCandidates([]);
            await refresh();
        } catch (error) {
            fail(error);
        }
    }

    async function acceptRequest(request) {
        try {
            await requestCatalog(`/friends/requests/${encodeURIComponent(request.from_user_id)}/accept`, 'POST');
            showNotice('Заявка принята', 'success');
            await refresh();
        } catch (error) {
            fail(error);
        }
    }

    async function declineRequest(request) {
        try {
            await requestCatalog(`/friends/requests/${encodeURIComponent(request.from_user_id)}`, 'DELETE');
            showNotice('Заявка отклонена', 'success');
            await refresh();
        } catch (error) {
            fail(error);
        }
    }

    async function cancelRequest(request) {
        try {
            await requestCatalog(`/friends/requests/${encodeURIComponent(request.to_user_id)}`, 'DELETE');
            showNotice('Заявка отозвана', 'success');
            await refresh();
        } catch (error) {
            fail(error);
        }
    }

    async function removeFriend(friend) {
        if (!window.confirm(`Удалить «${friend.nickname}» из друзей?`)) return;

        try {
            await requestCatalog(`/friends/${encodeURIComponent(friend.user_id)}`, 'DELETE');
            showNotice('Друг удалён', 'success');
            await refresh();
        } catch (error) {
            fail(error);
        }
    }

    searchRun.addEventListener('click', runSearch, { signal });
    searchInput.addEventListener('keydown', (event) => {
        if (event.key === 'Enter') {
            event.preventDefault();
            runSearch();
        }
    }, { signal });

    if (!currentUser) {
        setMessage('Войдите, чтобы работать со списком друзей.');
        showLogin();
        return;
    }

    refresh();
}
