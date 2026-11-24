"""Соединения и общий барьер записи для согласованной резервной копии."""

from contextlib import contextmanager
import os
import psycopg
from psycopg.rows import dict_row
from foundary.common import ApplicationError

WRITE_LOCK = 43600902


class Database:
    def __init__(self, dsn: str):
        self.dsn = dsn

    @classmethod
    def from_environment(cls):
        # libpq читает PG* из окружения; секрет не включается в командную строку.
        return cls(os.environ.get("FOUNDARY_DATABASE_URL", ""))

    @contextmanager
    def connection(self, *, write=False, cutover=True):
        with psycopg.connect(self.dsn, row_factory=dict_row) as conn:
            if write:
                self.write_barrier(conn, cutover=cutover)
            yield conn

    @staticmethod
    def write_barrier(conn, *, cutover=True):
        conn.execute("SELECT pg_advisory_xact_lock_shared(%s)", (WRITE_LOCK,))
        if cutover:
            row = conn.execute("SELECT backend FROM admin_runtime WHERE singleton").fetchone()
            if row is None or row["backend"] != "postgres":
                raise ApplicationError("STORAGE_NOT_ACTIVATED", "Перенос ещё не проверен и хранение не переключено.", 409)

    def ready(self, migration_dir):
        from foundary.storage.migrations import required_migrations
        with self.connection() as conn:
            rows = conn.execute("SELECT name, checksum FROM admin_schema_migrations ORDER BY name").fetchall()
        expected = required_migrations(migration_dir)
        if {r["name"]: r["checksum"] for r in rows} != {n: h for n, h, _ in expected}:
            raise ApplicationError("SCHEMA_NOT_READY", "Обязательные миграции не применены или изменены.", 503)
