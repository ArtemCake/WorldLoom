// frontend/src/js/features/users/profile.js

import { clearLegacyTokens } from '../auth/auth.js';
import { initAchievements } from './achievements.js';
import { initAvatarPreview } from './avatar-preview.js';
import { requestProfile, runProfileAction, showProfileStatus, unexpectedProfileResponse } from './profile-actions.js';

const initializedForms = new WeakSet();
const initializedOauthButtons = new WeakSet();
const ACTIONS = {
    details: { path: '/profile/update', method: 'PUT' },
    roles: { path: '/profile/roles', method: 'PATCH' },
    password: { path: '/profile/change-password', method: 'POST' },
    verification: { path: '/profile/resend-verification', method: 'POST' }
};

function lockSavedForm(form) {
    form.dataset.blocked = 'true';

    for (const control of form.querySelectorAll('button, input, select, textarea')) {
        control.disabled = true;
    }
}

async function submitProfileForm(form) {
    const kind = form.dataset.profileForm;
    const action = ACTIONS[kind];
    if (!action) return;

    const payload = new FormData(form);
    const avatar = payload.get('avatar');

    if (avatar instanceof File && !avatar.name) payload.delete('avatar');

    const box = form.querySelector('[data-profile-message]');

    await runProfileAction(form, box, async () => {
        const data = await requestProfile(action.path, action.method, payload);
        if (typeof data.message !== 'string' || !data.message) throw unexpectedProfileResponse();

        if (kind === 'password') {
            form.reset();
            lockSavedForm(form);
            clearLegacyTokens();
            window.location.assign('/login');
            return;
        }

        let message = data.message;

        if (kind === 'details' || kind === 'roles') {
            message += ' Обновите данные страницы по ссылке сверху, чтобы увидеть актуальное меню и состояние профиля.';
            lockSavedForm(form);
        }

        showProfileStatus(box, message, true);
    });
}

async function unlinkOAuthProvider(button) {
    const providerId = button.dataset.oauthUnlink;
    if (!providerId) return;

    const box = document.querySelector('[data-oauth-message]');

    await runProfileAction(button, box, async () => {
        const data = await requestProfile(`/auth/oauth/${encodeURIComponent(providerId)}`, 'DELETE');
        if (typeof data.message !== 'string' || !data.message) throw unexpectedProfileResponse();

        showProfileStatus(box, data.message, true);

        // Убрать отвязанную строку и показать пустое состояние, если список опустел.
        const item = button.closest('.profile-oauth__item');
        item?.remove();

        const list = document.querySelector('.profile-oauth__list');
        if (list && !list.querySelector('.profile-oauth__item')) {
            list.remove();

            const block = document.querySelector('[data-oauth-links]');
            if (block && !block.querySelector('.profile-oauth__empty')) {
                const empty = document.createElement('p');
                empty.className = 'profile-oauth__empty';
                empty.textContent = 'Внешние провайдеры не привязаны. Войти через них можно со страницы входа.';
                block.appendChild(empty);
            }
        }
    });
}

export function initProfile() {
    const root = document.querySelector('[data-profile-root]');
    if (!root) return;

    initAvatarPreview(root);

    for (const form of root.querySelectorAll('form[data-profile-form]')) {
        if (initializedForms.has(form)) continue;
        initializedForms.add(form);

        form.addEventListener('submit', (event) => {
            event.preventDefault();
            void submitProfileForm(form);
        });
    }

    for (const button of root.querySelectorAll('[data-oauth-unlink]')) {
        if (initializedOauthButtons.has(button)) continue;
        initializedOauthButtons.add(button);

        button.addEventListener('click', () => {
            void unlinkOAuthProvider(button);
        });
    }

    initAchievements();
}