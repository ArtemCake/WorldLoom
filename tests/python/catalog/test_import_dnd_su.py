# tests/python/catalog/test_import_dnd_su.py

"""Тесты импорта заклинаний с dnd.su.

Покрывают: парсер HTML-карточки (уровень, школа, компоненты, концентрация,
классы, заговор), создание школы и заклинания, пропуск дубликатов,
устойчивость пакета к ошибкам отдельных карточек.
"""

from __future__ import annotations

import os
import unittest
from uuid import uuid4

import httpx
from sqlalchemy import insert, select, text
from sqlalchemy.engine import make_url
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.pool import NullPool

from backend.app.infrastructure.database.model_registry import configure_models

configure_models()

from backend.app.modules.catalog.errors import CatalogConflict
from backend.app.modules.catalog.import_service import (
	DndSuSpell,
	SCHOOL_SLUGS,
	import_single_spell,
	import_spells_from_dnd_su,
	parse_spell_html,
)
from backend.app.modules.catalog.models.magic import MagicSchool, Spell
from backend.app.modules.game_systems.models.game_systems import GameSystem
from tests.python.rules.pg_support import (
	USER_INSERT_SQL,
	PostgresTestCase,
	apply_migrations,
	require_connection,
	system_values,
	user_values,
)


_GAME_SYSTEMS = GameSystem.__table__

# Минимальная карточка заклинания в структуре dnd.su (как у fireball).
_SPELL_HTML = """
<div class="card__body new-article" itemprop="articleBody">
<ul class="params card__article-body">
<li class="size-type-alignment">3 уровень, воплощение</li>
<li><strong>Время накладывания:</strong> 1 действие</li>
<li><strong>Дистанция:</strong> 150 футов</li>
<li><strong>Компоненты:</strong> В, С, М (шарик)</li>
<li><strong>Длительность:</strong> Мгновенная</li>
<li><strong>Классы:</strong> волшебник, чародей</li>
<li class="subsection desc"><div itemprop="description"><p>Описание заклинания.</p></div></li>
</ul>
</div>
"""

_NAME_SPAN = '<span data-copy="Огненный шар [Fireball]">'

_CANTRIP_HTML = """
<ul class="params card__article-body">
<li class="size-type-alignment">Заговор</li>
<li><strong>Время накладывания:</strong> 1 действие</li>
<li><strong>Дистанция:</strong> 30 футов</li>
<li><strong>Компоненты:</strong> В</li>
<li><strong>Длительность:</strong> Мгновенная</li>
<li><strong>Классы:</strong> волшебник</li>
</ul>
"""

_CONCENTRATION_HTML = """
<ul class="params card__article-body">
<li class="size-type-alignment">1 уровень, очарование</li>
<li><strong>Время накладывания:</strong> 1 действие</li>
<li><strong>Дистанция:</strong> 60 футов</li>
<li><strong>Компоненты:</strong> В, С</li>
<li><strong>Длительность:</strong> Концентрация, до 1 минуты</li>
<li><strong>Классы:</strong> бард</li>
</ul>
"""


def _with_name(html: str) -> str:
	return _NAME_SPAN + html


class SpellParserTests(unittest.TestCase):
	"""Юнит-тесты парсера HTML-карточки dnd.su."""

	def test_parse_fireball(self):
		html = _with_name(_SPELL_HTML)
		spell = parse_spell_html(html, "https://dnd.su/spells/205-fireball/")

		self.assertEqual(spell.name, "Огненный шар")
		self.assertEqual(spell.slug, "fireball")
		self.assertEqual(spell.level, 3)
		self.assertEqual(spell.school, "воплощение")
		self.assertEqual(spell.casting_time, "1 действие")
		self.assertEqual(spell.spell_range, "150 футов")
		self.assertEqual(spell.components, {"v": True, "s": True, "m": True})
		self.assertEqual(spell.duration, "Мгновенная")
		self.assertFalse(spell.requires_concentration)
		self.assertEqual(spell.classes, ["волшебник", "чародей"])
		self.assertEqual(spell.description, "Описание заклинания.")

	def test_parse_cantrip_level_zero(self):
		html = _with_name(_CANTRIP_HTML)
		spell = parse_spell_html(html, "https://dnd.su/spells/1-light/")

		self.assertEqual(spell.level, 0)
		self.assertIsNone(spell.school)
		self.assertEqual(spell.components, {"v": True})

	def test_parse_concentration_detected(self):
		html = _with_name(_CONCENTRATION_HTML)
		spell = parse_spell_html(html, "https://dnd.su/spells/2 charm/")

		self.assertEqual(spell.level, 1)
		self.assertEqual(spell.school, "очарование")
		self.assertTrue(spell.requires_concentration)
		self.assertNotIn("m", spell.components)

	def test_parse_missing_card_raises(self):
		with self.assertRaises(ValueError):
			parse_spell_html("<html><body>нет карточки</body></html>", "https://dnd.su/spells/1-x/")

	def test_school_slugs_cover_all_schools(self):
		self.assertEqual(len(SCHOOL_SLUGS), 8)


class ImportSpellTests(PostgresTestCase):
	"""Интеграционные тесты сервиса импорта."""

	async def asyncSetUp(self):
		raw_url = os.environ.get("WORLDLOOM_RULES_TEST_URL")
		if not raw_url:
			raise unittest.SkipTest("Нет WORLDLOOM_RULES_TEST_URL")

		url = make_url(raw_url)
		if url.drivername != "postgresql+asyncpg":
			raise RuntimeError("Должен использоваться postgresql+asyncpg")
		if not url.database or not url.database.endswith(("_test", "_tests")):
			raise RuntimeError("Имя базы должно заканчиваться на _test или _tests")

		await require_connection(url)

		self.schema = f"wl_imp_{uuid4().hex}"
		self.owner_id = uuid4()
		self.system_id = uuid4()

		self.admin_engine = create_async_engine(url, poolclass=NullPool, hide_parameters=True)
		self.engine = None
		self.addAsyncCleanup(self.cleanup_database)

		async with self.admin_engine.begin() as connection:
			await connection.execute(text(f'CREATE SCHEMA "{self.schema}"'))

		self.engine = create_async_engine(
			url,
			poolclass=NullPool,
			hide_parameters=True,
			isolation_level="READ COMMITTED",
			connect_args={
				"server_settings": {
					"search_path": self.schema,
					"lock_timeout": "5000",
					"statement_timeout": "10000",
				}
			},
		)
		self.sessions = async_sessionmaker(self.engine, expire_on_commit=False)

		async with self.engine.begin() as connection:
			await connection.run_sync(apply_migrations)
			await connection.execute(USER_INSERT_SQL, user_values(self.owner_id))
			await connection.execute(insert(_GAME_SYSTEMS).values(system_values(self.system_id)))

	async def cleanup_database(self):
		if self.engine is not None:
			await self.engine.dispose()

		try:
			async with self.admin_engine.begin() as connection:
				await connection.execute(text(f'DROP SCHEMA IF EXISTS "{self.schema}" CASCADE'))
		finally:
			await self.admin_engine.dispose()

	def _mock_client(self, responses: dict[str, httpx.Response]) -> httpx.AsyncClient:
		def handler(request: httpx.Request) -> httpx.Response:
			return responses.get(str(request.url), httpx.Response(404))

		return httpx.AsyncClient(transport=httpx.MockTransport(handler))

	async def test_import_creates_spell_and_school(self):
		spell = DndSuSpell(
			name="Огненный шар",
			slug="fireball",
			description="Описание.",
			level=3,
			school="воплощение",
			casting_time="1 действие",
			spell_range="150 футов",
			components={"v": True, "s": True, "m": True},
			duration="Мгновенная",
			is_ritual=False,
			requires_concentration=False,
			classes=["волшебник", "чародей"],
		)

		async with self.sessions() as session:
			created = await import_single_spell(session, self.system_id, self.owner_id, spell)
			await session.commit()

			self.assertEqual(created.name, "Огненный шар")
			self.assertEqual(created.slug, "fireball")
			self.assertEqual(created.level, 3)
			self.assertIsNotNone(created.school_id)
			self.assertEqual(created.visibility_scope, "public")

			school = await session.get(MagicSchool, created.school_id)
			self.assertIsNotNone(school)
			self.assertEqual(school.slug, "evocation")

	async def test_import_rejects_duplicate_slug(self):
		spell = DndSuSpell(
			name="Щит", slug="shield", description=None, level=1, school="ограждение",
			casting_time="1 реакция", spell_range="Личное", components={"v": True, "s": True},
			duration="Мгновенная", is_ritual=False, requires_concentration=False, classes=[],
		)

		async with self.sessions() as session:
			await import_single_spell(session, self.system_id, self.owner_id, spell)
			await session.commit()

		async with self.sessions() as session:
			with self.assertRaises(CatalogConflict):
				await import_single_spell(session, self.system_id, self.owner_id, spell)

	async def test_import_reuses_existing_school(self):
		spell_a = DndSuSpell(
			name="Щит", slug="shield", description=None, level=1, school="ограждение",
			casting_time="1 реакция", spell_range="Личное", components={"v": True, "s": True},
			duration="Мгновенная", is_ritual=False, requires_concentration=False, classes=[],
		)
		spell_b = DndSuSpell(
			name="Пожирание магии", slug="dispel-magic", description=None, level=3, school="ограждение",
			casting_time="1 действие", spell_range="120 футов", components={"v": True, "s": True},
			duration="Мгновенная", is_ritual=False, requires_concentration=False, classes=[],
		)

		async with self.sessions() as session:
			a = await import_single_spell(session, self.system_id, self.owner_id, spell_a)
			b = await import_single_spell(session, self.system_id, self.owner_id, spell_b)
			await session.commit()

			self.assertEqual(a.school_id, b.school_id)

			schools = await session.scalars(
				select(MagicSchool).where(MagicSchool.system_id == self.system_id)
			)
			self.assertEqual(len(list(schools)), 1)

	async def test_import_batch_handles_failures(self):
		urls = {
			"https://dnd.su/spells/205-fireball/": httpx.Response(
				200, text=_with_name(_SPELL_HTML)
			),
			"https://dnd.su/spells/999-missing/": httpx.Response(404),
		}
		client = self._mock_client(urls)

		async with self.sessions() as session:
			report = await import_spells_from_dnd_su(
				session,
				self.system_id,
				self.owner_id,
				["https://dnd.su/spells/205-fireball/", "https://dnd.su/spells/999-missing/"],
				client=client,
			)
			await session.commit()

		self.assertEqual(len(report.imported), 1)
		self.assertEqual(report.imported[0].slug, "fireball")
		self.assertEqual(len(report.failed), 1)
		self.assertIn("999-missing", report.failed[0][0])

	async def test_import_batch_skips_duplicate(self):
		spell = DndSuSpell(
			name="Огненный шар", slug="fireball", description=None, level=3, school="воплощение",
			casting_time="1 действие", spell_range="150 футов", components={"v": True},
			duration="Мгновенная", is_ritual=False, requires_concentration=False, classes=[],
		)
		async with self.sessions() as session:
			await import_single_spell(session, self.system_id, self.owner_id, spell)
			await session.commit()

		urls = {"https://dnd.su/spells/205-fireball/": httpx.Response(200, text=_with_name(_SPELL_HTML))}
		client = self._mock_client(urls)

		async with self.sessions() as session:
			report = await import_spells_from_dnd_su(
				session, self.system_id, self.owner_id, ["https://dnd.su/spells/205-fireball/"], client=client,
			)

		self.assertEqual(len(report.imported), 0)
		self.assertEqual(len(report.skipped), 1)


if __name__ == "__main__":
	unittest.main()