"""Хранилище редакций настроек без перезаписи истории."""

import json
from psycopg.types.json import Jsonb
from psycopg.errors import UniqueViolation
from foundary.common import ApplicationError


class PostgresSettingsWriter:
    def __init__(self, db):
        self.db = db

    def append(self, revision):
        try:
            with self.db.connection(write=True) as conn:
                conn.execute("INSERT INTO settings_revisions(revision_id,definition_id,kind,body,checksum,actor,reason,restored_from) VALUES (%s,%s,%s,%s,%s,%s,%s,%s)", (revision.revision_id, revision.definition_id, revision.kind, Jsonb(json.loads(revision.body_json)), revision.checksum, revision.audit.actor, revision.audit.reason, revision.restored_from))
        except UniqueViolation:
            raise ApplicationError("REVISION_CONFLICT", "Редакция уже сохранена.", 409) from None


class PostgresSettingsReader:
    def __init__(self, db):
        self.db = db

    def get(self, revision_id):
        with self.db.connection() as conn:
            row = conn.execute("SELECT * FROM settings_revisions WHERE revision_id=%s", (revision_id,)).fetchone()
        if row is None:
            raise ApplicationError("SETTINGS_NOT_FOUND", "Редакция настроек не найдена.", 404)
        return row

    def history(self, definition_id):
        with self.db.connection() as conn:
            return conn.execute("SELECT * FROM settings_revisions WHERE definition_id=%s ORDER BY created_at,revision_id", (definition_id,)).fetchall()
