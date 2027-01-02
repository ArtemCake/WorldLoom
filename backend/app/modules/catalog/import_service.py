# backend/app/modules/catalog/import_service.py

"""Импорт заклинаний с внешнего справочника dnd.su.

dnd.su отдаёт server-rendered HTML: данные заклинания лежат в карточке
``card-title`` + ``ul.params``. Парсер не зависит от внешних HTML-библиотек.
HTTP-клиент передаётся снаружи (паттерн OAuth), чтобы тесты подменяли сеть.
"""

from __future__ import annotations

import html as html_lib
import re
from dataclasses import dataclass, field
from uuid import UUID

import httpx
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from backend.app.modules.catalog.errors import CatalogConflict
from backend.app.modules.catalog.models.magic import MagicSchool, Spell


DND_SU_BASE_URL = "https://dnd.su"
DND_SU_TIMEOUT = httpx.Timeout(15.0, connect=10.0)

# Соответствие названий школ dnd.su (строчными) каноническим слагам.
SCHOOL_SLUGS: dict[str, str] = {
	"воплощение": "evocation",
	"вызов": "conjuration",
	"иллюзия": "illusion",
	"некромантия": "necromancy",
	"ограждение": "abjuration",
	"очарование": "enchantment",
	"преобразование": "transmutation",
	"прорицание": "divination",
}

# Отображение слага школы в человекочитаемое имя для создания записи.
SCHOOL_NAMES: dict[str, str] = {
	"evocation": "Воплощение",
	"conjuration": "Вызов",
	"illusion": "Иллюзия",
	"necromancy": "Некромантия",
	"abjuration": "Ограждение",
	"enchantment": "Очарование",
	"transmutation": "Преобразование",
	"divination": "Прорицание",
}


@dataclass
class DndSuSpell:
	"""Распарсенное заклинание с dnd.su."""

	name: str
	slug: str
	description: str | None
	level: int
	school: str | None
	casting_time: str
	spell_range: str
	components: dict[str, bool]
	duration: str
	is_ritual: bool
	requires_concentration: bool
	classes: list[str] = field(default_factory=list)


@dataclass
class ImportReport:
	"""Итог пакетного импорта."""

	imported: list[Spell] = field(default_factory=list)
	skipped: list[str] = field(default_factory=list)
	failed: list[tuple[str, str]] = field(default_factory=list)


def _strip_tags(text: str) -> str:
	"""Убрать HTML-теги и раскодировать сущности."""
	return html_lib.unescape(re.sub(r"<[^>]+>", "", text)).strip()


def _extract_field(html_text: str, label: str) -> str:
	"""Извлечь значение поля вида ``<strong>Метка:</strong> значение``."""
	match = re.search(
		rf"<strong>\s*{re.escape(label)}\s*:\s*</strong>\s*([^<]+)",
		html_text,
	)
	return match.group(1).strip() if match else ""


def parse_spell_html(html_text: str, url: str) -> DndSuSpell:
	"""Распарсить HTML-страницу заклинания dnd.su.

	Бросает ``ValueError``, если страница не похожа на карточку заклинания.
	"""
	slug_match = re.search(r"/spells/\d+-([^/]+)/?", url)
	slug = slug_match.group(1) if slug_match else ""

	name_match = re.search(r'<span data-copy="([^"]+)">', html_text)
	if not name_match:
		raise ValueError("Страница не содержит карточку заклинания")
	name = _strip_tags(name_match.group(1))
	# Отбрасываем хвостовой англоязычный блок «[Fireball]».
	name = re.sub(r"\s*\[[^\]]+\]\s*$", "", name).strip()

	# Уровень и школа: первый <li class="size-type-alignment">.
	level = 0
	school: str | None = None
	ls_match = re.search(
		r'<li class="size-type-alignment">([^<]+)</li>', html_text
	)
	if ls_match:
		ls_text = ls_match.group(1).strip().lower()
		if "заговор" in ls_text:
			level = 0
		else:
			level_match = re.match(r"(\d+)\s*уровень", ls_text)
			if level_match:
				level = int(level_match.group(1))
			school_match = re.search(r",\s*([а-яё]+)", ls_text)
			if school_match:
				school = school_match.group(1)

	casting_time = _extract_field(html_text, "Время накладывания")
	spell_range = _extract_field(html_text, "Дистанция")
	components_text = _extract_field(html_text, "Компоненты")
	duration = _extract_field(html_text, "Длительность")
	classes_text = _extract_field(html_text, "Классы")

	# Отбрасываем описание материального компонента в скобках, чтобы буквы
	# из его текста («серы», «шарик») не давали ложных срабатываний.
	components_part = re.sub(r"\(.*\)", "", components_text).lower()
	components: dict[str, bool] = {}
	if "в" in components_part:
		components["v"] = True
	if "с" in components_part:
		components["s"] = True
	if "м" in components_part:
		components["m"] = True

	requires_concentration = "концентрац" in duration.lower()

	classes = (
		[c.strip() for c in classes_text.split(",") if c.strip()]
		if classes_text
		else []
	)

	description: str | None = None
	desc_match = re.search(
		r'<div itemprop="description">([\s\S]+?)</div>\s*</li>', html_text
	)
	if desc_match:
		description = _strip_tags(desc_match.group(1)) or None

	return DndSuSpell(
		name=name,
		slug=slug,
		description=description,
		level=level,
		school=school,
		casting_time=casting_time,
		spell_range=spell_range,
		components=components,
		duration=duration,
		is_ritual=False,
		requires_concentration=requires_concentration,
		classes=classes,
	)


async def _get_or_create_school(
	session: AsyncSession,
	system_id: UUID,
	owner_id: UUID,
	school_name: str,
) -> UUID | None:
	"""Найти школу системы по названию dnd.su или создать её."""
	slug = SCHOOL_SLUGS.get(school_name.lower())
	if slug is None:
		return None

	school = await session.scalar(
		select(MagicSchool).where(
			MagicSchool.system_id == system_id,
			MagicSchool.slug == slug,
		)
	)
	if school is not None:
		return school.id

	school = MagicSchool(
		system_id=system_id,
		owner_id=owner_id,
		name=SCHOOL_NAMES.get(slug, school_name.capitalize()),
		slug=slug,
		visibility_scope="public",
	)
	session.add(school)
	await session.flush()
	return school.id


async def import_single_spell(
	session: AsyncSession,
	system_id: UUID,
	owner_id: UUID,
	spell: DndSuSpell,
) -> Spell:
	"""Создать заклинание в системе из распарсенных данных.

	Бросает ``CatalogConflict``, если заклинание с таким слагом уже есть.
	"""
	existing = await session.scalar(
		select(Spell.id).where(
			Spell.system_id == system_id,
			Spell.slug == spell.slug,
		)
	)
	if existing is not None:
		raise CatalogConflict(f"Заклинание «{spell.slug}» уже импортировано.")

	school_id = None
	if spell.school:
		school_id = await _get_or_create_school(session, system_id, owner_id, spell.school)

	spell_obj = Spell(
		system_id=system_id,
		owner_id=owner_id,
		name=spell.name,
		slug=spell.slug,
		description=spell.description,
		level=spell.level,
		school_id=school_id,
		casting_time=spell.casting_time or "1 действие",
		range=spell.spell_range or "1 футов",
		components=spell.components or {"v": False, "s": False},
		duration=spell.duration or "Мгновенная",
		is_ritual=spell.is_ritual,
		requires_concentration=spell.requires_concentration,
		classes=spell.classes or None,
		visibility_scope="public",
	)
	session.add(spell_obj)
	await session.flush()
	return spell_obj


async def import_spells_from_dnd_su(
	session: AsyncSession,
	system_id: UUID,
	owner_id: UUID,
	spell_urls: list[str],
	client: httpx.AsyncClient | None = None,
) -> ImportReport:
	"""Импортировать пакет заклинаний с dnd.su.

	Каждая позиция — полный URL карточки (``https://dnd.su/spells/205-fireball/``).
	Ошибки отдельной карточки не валят весь импорт: они попадают в ``failed``.
	"""
	should_close = client is None
	if client is None:
		client = httpx.AsyncClient(timeout=DND_SU_TIMEOUT)

	report = ImportReport()
	try:
		for url in spell_urls:
			try:
				response = await client.get(url)
				response.raise_for_status()
				spell = parse_spell_html(response.text, url)
				created = await import_single_spell(session, system_id, owner_id, spell)
				report.imported.append(created)
			except CatalogConflict as exc:
				report.skipped.append(str(exc))
			except (httpx.HTTPError, ValueError) as exc:
				report.failed.append((url, str(exc)))
	finally:
		if should_close:
			await client.aclose()

	return report