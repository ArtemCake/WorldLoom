# tools/schema_drift_probe.py

"""Сравнить схему после миграций с метаданными моделей.

Поднимает временную схему в тестовой базе, применяет всю цепочку ревизий
Alembic и выводит расхождение с target_metadata: недостающие таблицы,
индексы, внешние ключи. Использовать перед созданием новой ревизии, чтобы
убедиться, что модели и миграции синхронны.

Запуск:
    WORLDLOOM_RULES_TEST_URL=postgresql+asyncpg://user:pass@host:5432/db \
        python tools/schema_drift_probe.py
"""

from __future__ import annotations

import asyncio
import os
import sys
from pathlib import Path

from alembic.autogenerate import compare_metadata
from alembic.migration import MigrationContext
from sqlalchemy import text
from sqlalchemy.engine import make_url
from sqlalchemy.ext.asyncio import create_async_engine
from sqlalchemy.pool import NullPool

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from backend.app.infrastructure.database.model_registry import configure_models  # noqa: E402

configure_models()

from backend.app.infrastructure.database.model_registry import load_models  # noqa: E402
from tests.python.rules.pg_support import apply_migrations  # noqa: E402


PROBE_SCHEMA = "worldloom_schema_probe"


async def main() -> int:
    raw = os.environ.get("WORLDLOOM_RULES_TEST_URL")

    if not raw:
        print("Не задан WORLDLOOM_RULES_TEST_URL")
        return 1

    url = make_url(raw)
    engine = create_async_engine(url, poolclass=NullPool, hide_parameters=True)
    metadata = load_models()

    try:
        async with engine.connect() as connection:
            await connection.execute(text(f"DROP SCHEMA IF EXISTS {PROBE_SCHEMA} CASCADE"))
            await connection.execute(text(f"CREATE SCHEMA {PROBE_SCHEMA}"))
            await connection.execute(text(f"SET search_path TO {PROBE_SCHEMA}, public"))
            await connection.run_sync(apply_migrations)
            await connection.commit()

            def _diff(sync_conn):
                context = MigrationContext.configure(
                    connection=sync_conn,
                    opts={
                        "target_metadata": metadata,
                        "compare_type": True,
                        "compare_server_default": True,
                        "include_schemas": False,
                    },
                )
                return compare_metadata(context, metadata)

            diffs = await connection.run_sync(_diff)
            await connection.execute(text(f"DROP SCHEMA IF EXISTS {PROBE_SCHEMA} CASCADE"))
            await connection.commit()
    finally:
        await engine.dispose()

    if not diffs:
        print("Расхождений нет: миграции соответствуют моделям.")
        return 0

    print(f"Расхождений: {len(diffs)}")

    for item in diffs:
        print(repr(item))

    return 0


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
