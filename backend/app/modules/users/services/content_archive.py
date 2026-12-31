# backend/app/modules/users/services/content_archive.py

"""Архив содержимого владельца при безвозвратном удалении аккаунта.

ТЗ §9 (ПР-33): при удалении владельца кампании и публикации архивируются
без передачи; неопубликованные разработки и неиспользуемая личная библиотека
удаляются, использованные зависимости сохраняются в архиве. Новые сессии и
правки архива запрещены; прежняя видимость не расширяется.

Правила разбора карточек системы. Система считается использованной зависимостью,
если на неё есть:

* опубликованный комплект (``game_system_versions``);
* игра (``games.system_id``);
* связанная производная (``origin_system_id``);
* сущность её каталога, на которую ссылается таблица вне каталога (персонаж,
  игра, карта, сообщение и т. д.).

Использованная карточка архивируется (``is_active = False``), а не удаляется:
``games.system_id`` ссылается на карточку с ``CASCADE``, и удаление стёрло бы
чужие игры молча, а ``game_system_versions``, ``origin_system_id`` и ссылки
каталога запрещают удаление на уровне схемы (``RESTRICT``).

Неопубликованная разработка без внешних ссылок удаляется: каскадно уходят
её каталог (расы, заклинания, НПС и прочая личная библиотека), черновики,
делегированные права и блокировки элементов. Так «неиспользуемая личная
библиотека» удаляется, а не остаётся сиротой с ``owner_id = NULL``.

Связь «производная» задана отдельным подзапросом: self-referencing ``EXISTS``
над той же таблицей не кореллируется и молча давал бы ложную пустоту.

Выполняет flush, но не commit и не rollback; транзакцией управляет вызывающий
слой. Права не передаются: ``owner_id`` и ``master_id`` обнулит внешний ключ
``SET NULL`` при удалении аккаунта.
"""

from __future__ import annotations
from uuid import UUID
from sqlalchemy import delete, exists, or_, select, update
from sqlalchemy.ext.asyncio import AsyncSession
from backend.app.infrastructure.database.model_registry import load_models
from backend.app.modules.game_systems.models.game_systems import GameSystem
from backend.app.modules.game_systems.models.system_versions import GameSystemVersion
from backend.app.modules.games.models.lobby import Game


#: Таблицы личной библиотеки каталога с ``owner_id``. Системные таблицы
#: (системы, персонажи, сессии, права, аудит и т. п.) разбираются отдельно.
CATALOG_OWNER_TABLES: frozenset[str] = frozenset({
	"abilities", "armor_types", "backgrounds", "bestiary", "classes",
	"creature_sizes", "creature_types", "damage_types", "effects", "equipment",
	"feats", "homebrew_rules", "item_types", "languages", "lore_entries",
	"magic_schools", "map_objects", "npc_types", "npcs", "origins", "races",
	"rarities", "rule_articles", "rule_books", "rule_engines",
	"skill_characteristic_map", "skills", "spell_levels", "spells", "subclasses",
	"tokens", "weapon_types", "worlds",
})


def _catalog_references() -> dict[str, list[tuple[str, str]]]:
	"""Ссылки каталога на таблицы-потребители: ``(таблица, колонка)``.

	Потребителем считается таблица вне каталога: её ссылка на сущность делает
	сущность использованной зависимостью. Ссылки между каталожными таблицами
	(языковые связи, метки и т. п.) не учитываются: они подчинены самой
	сущности и удаляются каскадно вместе с ней.
	"""
	metadata = load_models()
	references: dict[str, list[tuple[str, str]]] = {name: [] for name in CATALOG_OWNER_TABLES}

	for table_name, table in metadata.tables.items():
		if table_name in CATALOG_OWNER_TABLES:
			continue

		for foreign_key in table.foreign_keys:
			target = foreign_key.column.table.name
			if target in references:
				references[target].append((table_name, foreign_key.parent.name))

	return references


async def _catalog_used_system_ids(session: AsyncSession, user_id: UUID) -> set[UUID]:
	"""Идентификаторы систем, чей каталог используется внешними ссылками.

	Система с расой, на которую ссылается персонаж другого пользователя, —
	использованная зависимость: её нельзя удалять каскадом, иначе персонаж
	остался бы без расы (``characters.race_id`` запрещает удаление).
	"""
	metadata = load_models()
	used: set[UUID] = set()

	for table_name, consumers in _catalog_references().items():
		if not consumers:
			continue

		table = metadata.tables[table_name]

		if "system_id" not in table.columns:
			# Сущности без привязки к системе (миры, правила книг, жетоны)
			# не определяют состоятельность карточки: разбираются вместе с ней.
			continue

		for consumer_table, consumer_column in consumers:
			consumer = metadata.tables[consumer_table]
			used.update(
				(
					await session.execute(
						select(table.c.system_id)
						.join(consumer, getattr(consumer.c, consumer_column) == table.c.id)
						.where(table.c.owner_id == user_id)
						.distinct()
					)
				).scalars().all()
			)

	return used


async def archive_owner_content(session: AsyncSession, user_id: UUID) -> None:
	"""Подготовить содержимое владельца к безвозвратному удалению аккаунта."""
	# Кампании владельца архивируются без передачи: запись остаётся и остаётся
	# закрытой для новых правок, мастер обнулится каскадом SET NULL.
	await session.execute(
		update(Game)
		.where(Game.master_id == user_id, Game.status != "archived")
		.values(status="archived")
	)

	referenced_as_origin = select(GameSystem.origin_system_id).where(
		GameSystem.origin_system_id.isnot(None)
	)

	catalog_used = await _catalog_used_system_ids(session, user_id)

	# Признаки использованности объединяются через ``OR``: достаточно любого
	# из них, чтобы карточку нельзя было удалять.
	conditions = [
		exists(select(GameSystemVersion.id).where(GameSystemVersion.system_id == GameSystem.id)),
		exists(select(Game.id).where(Game.system_id == GameSystem.id)),
		GameSystem.id.in_(referenced_as_origin),
	]

	if catalog_used:
		conditions.append(GameSystem.id.in_(catalog_used))

	in_use = (
		select(GameSystem.id)
		.where(GameSystem.owner_id == user_id)
		.where(or_(*conditions))
	)

	await session.execute(
		update(GameSystem).where(GameSystem.id.in_(in_use)).values(is_active=False)
	)

	# Неопубликованная разработка без внешних ссылок удаляется вместе со своим
	# каталогом. Видимость архивных карточек не расширяется: ``visibility_scope``
	# не меняется, права не передаются.
	unused = (
		select(GameSystem.id)
		.where(GameSystem.owner_id == user_id)
		.where(GameSystem.id.notin_(in_use))
	)

	await session.execute(delete(GameSystem).where(GameSystem.id.in_(unused)))
