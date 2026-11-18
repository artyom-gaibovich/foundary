"""Последовательные атомарные миграции с проверкой уже применённого содержимого."""

import hashlib
from pathlib import Path
from foundary.common import ApplicationError
from foundary.storage.postgres import WRITE_LOCK


def required_migrations(directory):
    files = sorted(Path(directory).glob("[0-9][0-9][0-9]_*.sql"))
    if not files:
        raise ApplicationError("MIGRATIONS_MISSING", "Не найдены обязательные миграции.", 503)
    return [(p.name, hashlib.sha256(p.read_bytes()).hexdigest(), p.read_text()) for p in files]


def migrate(db, directory):
    migrations = required_migrations(directory)
    with db.connection() as conn:
        conn.execute("SELECT pg_advisory_xact_lock(%s)", (WRITE_LOCK,))
        conn.execute("CREATE TABLE IF NOT EXISTS admin_schema_migrations (name text PRIMARY KEY, checksum text NOT NULL, applied_at timestamptz NOT NULL DEFAULT now())")
        existing = {r["name"]: r["checksum"] for r in conn.execute("SELECT name, checksum FROM admin_schema_migrations").fetchall()}
        if set(existing) - {n for n, _, _ in migrations}:
            raise ApplicationError("MIGRATION_HISTORY_INVALID", "В базе есть неизвестные миграции.", 503)
        for name, digest, sql in migrations:
            if name in existing:
                if existing[name] != digest:
                    raise ApplicationError("MIGRATION_CHECKSUM_MISMATCH", "Изменена применённая миграция: " + name, 503)
                continue
            if any(n > name for n in existing):
                raise ApplicationError("MIGRATION_ORDER_INVALID", "Нарушена последовательность миграций.", 503)
            conn.execute(sql)
            conn.execute("INSERT INTO admin_schema_migrations(name, checksum) VALUES (%s, %s)", (name, digest))
