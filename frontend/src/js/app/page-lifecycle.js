// frontend/src/js/app/page-lifecycle.js

import { initAdminPanel } from '../features/admin/admin.js';
import { initAuthPage } from '../features/auth/auth.js';
import { initMfaSetup } from '../features/auth/mfa-setup.js';
import { initCookieBanner } from '../features/legal/cookie-banner.js';
import { initDeleteAccountModal } from '../features/users/delete-account.js';
import { initProfile } from '../features/users/profile.js';
import { initGlobalUI } from '../shared/ui/ui.js';
import { initCharactersPage } from '../features/characters/my-characters-page.js';
import { initSheetEditor } from '../features/characters/sheet-editor.js';
import { initWorldsPage } from '../features/worlds/my-worlds-page.js';
import { initMediaPage } from '../features/media/media-page.js';
import { initGameProposals } from '../features/games/game-proposals.js';
import { initGameRealtime } from '../features/games/game-realtime.js';
import { initCatalogFriends } from '../features/catalog/friends-page.js';
import { initCatalogLore } from '../features/catalog/lore-page.js';
import { initCatalogNpcs } from '../features/catalog/npcs-page.js';
import { initCatalogReference } from '../features/catalog/reference-page.js';
import { initDiceRoller } from '../features/catalog/dm-tools.js';
import { initDndImport } from '../features/catalog/content-management.js';
import { initGameSystemsCatalog } from '../features/game-systems/pages/catalog-page.js';
import { initGameSystemEditor } from '../features/game-systems/pages/editor-page.js';
import { initElementLocks } from '../features/game-systems/pages/element-locks.js';
import { initMapAudioZones } from '../features/maps/map-audio-zones.js';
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
    initElementLocks();
    initMapAudioZones();
    initCatalogReference();
    initCatalogNpcs();
    initCatalogLore();
    initCatalogFriends();
    initDiceRoller();
    initDndImport();
    initCharactersPage();
    initSheetEditor();
    initWorldsPage();
    initMediaPage();
    initGameProposals();
    initGameRealtime();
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