// frontend/src/js/app/page-lifecycle.js

import { initAdminPanel } from '../features/admin/admin.js';
import { initAuthPage } from '../features/auth/auth.js';
import { initMfaSetup } from '../features/auth/mfa-setup.js';
import { initCookieBanner } from '../features/legal/cookie-banner.js';
import { initDeleteAccountModal } from '../features/users/delete-account.js';
import { initProfile } from '../features/users/profile.js';
import { initGlobalUI } from '../shared/ui/ui.js';
import { initCatalogFriends } from '../features/catalog/friends-page.js';
import { initCatalogLore } from '../features/catalog/lore-page.js';
import { initCatalogNpcs } from '../features/catalog/npcs-page.js';
import { initCatalogReference } from '../features/catalog/reference-page.js';
import { initGameSystemsCatalog } from '../features/game-systems/pages/catalog-page.js';
import { initGameSystemEditor } from '../features/game-systems/pages/editor-page.js';
import { initRulesCatalog } from '../features/rules/catalog/catalog-page.js';
import { initRulesWorkspace } from '../features/rules/authoring/authoring-page.js';
import { initRulesBookCreation } from '../features/rules/books/book-create-page.js';

let lifecycleBound = false;

export function initPage() {
    initGlobalUI();
    initCookieBanner();
    initAuthPage();
    initProfile();
    initMfaSetup();
    initDeleteAccountModal();
    initRulesWorkspace();
    initRulesBookCreation();
    initAdminPanel();
    initGameSystemsCatalog();
    initRulesCatalog();
    initGameSystemEditor();
    initCatalogReference();
    initCatalogNpcs();
    initCatalogLore();
    initCatalogFriends();
}

export function setupPageLifecycle() {
    if (lifecycleBound) return;
    lifecycleBound = true;

    document.addEventListener('htmx:afterSettle', initPage);
    document.addEventListener('htmx:historyRestore', initPage);

    if (document.readyState === 'loading') {
        document.addEventListener('DOMContentLoaded', initPage, { once: true });
    } else {
        initPage();
    }
}