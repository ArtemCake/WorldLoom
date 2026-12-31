// frontend/src/js/features/maps/map-audio-zones.js

// Управление пространственными аудио-зонами карты.
// Аудиозона привязана к карте и имеет геометрию в формате GeoJSON,
// источник звука, громкость, кривую затухания и другие параметры.

import { requestMapJson } from './map-http.js';

const initializedRoots = new WeakSet();

export function initMapAudioZones() {
    const root = document.querySelector('[data-map-audio-zones]');

    if (!root || initializedRoots.has(root)) return;

    const mapId = root.dataset.mapId;
    const message = root.querySelector('[data-map-audio-message]');
    const listContainer = root.querySelector('[data-map-audio-list]');
    const createForm = root.querySelector('[data-audio-zone-form]');
    const createError = root.querySelector('[data-audio-zone-error]');

    if (!mapId) return;

    initializedRoots.add(root);

    const controller = new AbortController();
    const { signal } = controller;

    function setMessage(text, isError = false) {
        if (!message) return;
        message.textContent = text;
        message.classList.toggle('lobby-page__message--error', isError);
    }

    function setCreateError(text) {
        if (!createError) return;
        createError.textContent = text || '';
    }

    async function deleteZone(zoneId) {
        if (!window.confirm('Удалить эту аудио-зону?')) return;

        setMessage('Удаление аудио-зоны…');

        try {
            await requestMapJson(`/maps/${encodeURIComponent(mapId)}/audio-zones/${encodeURIComponent(zoneId)}`, {
                method: 'DELETE'
            });

            setMessage('Аудиозона удалена. Обновите страницу.');
        } catch (error) {
            setMessage(error instanceof Error ? error.message : 'Не удалось удалить аудио-зону.', true);
        }
    }

    async function createZone(event) {
        event.preventDefault();
        setCreateError('');

        if (!createForm) return;

        if (!document.querySelector('meta[name="csrf-token"]')?.content) {
            setCreateError('Не найден защитный токен. Обновите страницу.');
            return;
        }

        const formData = new FormData(createForm);
        const soundSourceUrl = String(formData.get('sound_source_url') || '').trim();
        const volumeDb = Number(formData.get('volume_db') || 0);
        const maxDistance = Number(formData.get('max_distance') || 100);
        const falloffCurve = String(formData.get('falloff_curve') || 'logarithmic');
        const acousticMaterial = String(formData.get('acoustic_material') || '').trim() || null;
        const isLooping = formData.has('is_looping');
        const isMutedByDefault = formData.has('is_muted_by_default');
        const geometryText = String(formData.get('geometry_geojson') || '').trim();

        if (!soundSourceUrl) {
            setCreateError('Укажите URL источника звука.');
            return;
        }

        let geometryGeojson;

        try {
            geometryGeojson = JSON.parse(geometryText);
        } catch {
            setCreateError('Геометрия должна быть корректным GeoJSON.');
            return;
        }

        const payload = {
            sound_source_url: soundSourceUrl,
            volume_db: volumeDb,
            max_distance: maxDistance,
            falloff_curve: falloffCurve,
            acoustic_material: acousticMaterial,
            is_looping: isLooping,
            is_muted_by_default: isMutedByDefault,
            geometry_geojson: geometryGeojson
        };

        const submitButton = createForm.querySelector('[data-audio-zone-submit]');
        if (submitButton) submitButton.disabled = true;

        setMessage('Создание аудио-зоны…');

        try {
            await requestMapJson(`/maps/${encodeURIComponent(mapId)}/audio-zones`, {
                method: 'POST',
                body: payload
            });

            setMessage('Аудиозона создана. Обновите страницу, чтобы увидеть её в списке.');
            createForm.reset();
        } catch (error) {
            setCreateError(error instanceof Error ? error.message : 'Не удалось создать аудио-зону.');
        } finally {
            if (submitButton) submitButton.disabled = false;
        }
    }

    // Обработчики кнопок удаления.
    root.addEventListener('click', (event) => {
        const deleteButton = event.target.closest('[data-audio-zone-delete]');
        if (deleteButton) {
            const zoneId = deleteButton.dataset.audioZoneDelete;
            if (zoneId) deleteZone(zoneId);
        }
    }, { signal });

    // Обработчик формы создания.
    if (createForm) {
        createForm.addEventListener('submit', createZone, { signal });
    }

    setMessage('');

    document.addEventListener('htmx:beforeCleanupElement', (event) => {
        if (event.detail?.elt !== root && !event.detail?.elt?.contains(root)) return;
        controller.abort();
    }, { signal });
}