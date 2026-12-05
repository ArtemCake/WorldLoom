// frontend/src/js/features/game-systems/editor/presets/preset-rulebook.js

import { BOOK_DESIGN_CHAPTERS } from '../../book/book-design-catalog.js';

/**
 * Переносит описания глав в profile.rulebook.
 *
 * Описания задаются таблицей {код главы: {код поля: текст}} и берутся из
 * каталога BOOK_DESIGN_CHAPTERS: глава принимает только те поля, которые в
 * каталоге объявлены, поэтому опечатка в коде поля падает сразу, а не
 * превращается в невидимую запись в книге.
 *
 * Если у главы уже есть поля (например, унаследованные от базового пресета),
 * они сохраняются, а перезаписываются только переданные.
 */
export function applyPresetRulebook(profile, descriptions, options = {}) {
    const { unusedChapters = [] } = options;
    const rulebook = profile.rulebook ?? {};

    for (const chapter of BOOK_DESIGN_CHAPTERS) {
        const overrides = descriptions[chapter.code];

        if (!overrides) {
            continue;
        }

        const current = rulebook[chapter.code];
        const fields = { ...current?.fields };

        for (const [code, text] of Object.entries(overrides)) {
            if (!Object.hasOwn(chapter.fields, code)) {
                throw new Error(`В главе «${chapter.code}» нет поля «${code}»`);
            }

            if (typeof text !== 'string' || text.trim() === '') {
                throw new Error(`Поле «${chapter.code}.${code}» не может быть пустым`);
            }

            fields[code] = text;
        }

        rulebook[chapter.code] = {
            label: current?.label ?? chapter.title,
            status: current?.status
                ?? (unusedChapters.includes(chapter.code) ? 'unused' : 'described'),
            fields
        };
    }

    profile.rulebook = rulebook;

    return profile;
}

/** Количество глав, описанных в профиле (для тестов пресетов). */
export function describedChapterCount(profile) {
    return Object.values(profile.rulebook ?? {})
        .filter((chapter) => chapter.status === 'described').length;
}
