// frontend/src/js/features/game-systems/editor/engine-presets.js

import {createDnd5e2014NumericProfile} from './presets/dnd5e-2014.js';
import {createDnd5e2024NumericProfile} from './presets/dnd5e-2024.js';
import {createPathfinder2eRemasterNumericProfile} from './presets/pf2e-remaster.js';

function emptyProfile() {
	return {
		schema_version: 3,
		calculations: {
			attributes: {},
			derived: {}
		},
		initial_attributes: {}
	};
}

const PRESETS = [
	{
		code: 'custom',
		name: 'Свои правила — с нуля',
		description:
		'Пустая числовая основа. Вы самостоятельно добавляете ' +
		'показатели, начальные значения и формулы.',
		create: emptyProfile
	},
	{
		code: 'dnd5e_2014_srd51',
		name: 'D&D 5e 2014 / SRD 5.1 — базовые расчёты',
		description:
		'Характеристики, модификаторы, уровень, бонус мастерства, ' +
		'спасброски, 18 навыков и базовые пассивные значения. ' +
		'Инициатива и КД без дополнительных эффектов. ' +
		'Классовые механики, ресурсы и игровые действия ' +
		'ещё не подключены.',
		create: createDnd5e2014NumericProfile
	},
	{
		code: 'dnd5e_2024',
		name: 'D&D 5e 2024 — числовая основа',
		description:
		'Редакция 2024 отдельным шаблоном: характеристики и модификаторы, ' +
		'уровень, бонус мастерства, спасброски, 18 навыков, КД, инициатива, ' +
		'атаки и урон. Добавлены степень истощения, классовые ресурсы ' +
		'(ярость, вдохновение барда, ци, волна действий, второй ветер) ' +
		'с восстановлением от короткого и продолжительного отдыха ' +
		'и книга правил редакции 2024.',
		create: createDnd5e2024NumericProfile
	},
	{
		code: 'pf2e_remaster',
		name: 'Pathfinder 2e Remaster — числовая основа',
		description:
		'Своя основа на рангах владения: шесть характеристик, уровень, ' +
		'ранги навыков, спасбросков, защиты и класса сложности, ' +
		'КД по типу доспеха, инициатива через Восприятие, бросок атаки ' +
		'и урона с критическими костями. Учтены состояния со штрафами, ' +
		'«умирает» и «ранен», Очки Фокуса и ежедневные использования. ' +
		'Формулы и оценки D&D сюда не переносятся.',
		create: createPathfinder2eRemasterNumericProfile
	}
];

export function listEnginePresets() {
	return PRESETS.map(({ code, name, description }) => ({
		code,
		name,
		description
	}));
}

export function createEnginePreset(code) {
	const preset = PRESETS.find((item) => item.code === code);

	if (!preset) {
		throw new Error('Неизвестный стартовый шаблон движка.');
	}

	// Фабрика каждый раз создаёт независимый профиль.
	return preset.create();
}
