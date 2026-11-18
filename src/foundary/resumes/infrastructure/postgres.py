"""Раздельные реализации записи и чтения целой версии."""

import json
from psycopg.errors import UniqueViolation
from psycopg.types.json import Jsonb
from foundary.common import ApplicationError


class PostgresVersionWriter:
    def __init__(self, db):
        self.db = db

    def append(self, version):
        try:
            with self.db.connection(write=True) as conn:
                conn.execute("INSERT INTO resume_versions(version_id,resume_id,candidate_id,structure_revision_id,parent_version_id,body,checksum,actor,reason) VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s)", (version.version_id, version.resume_id, version.candidate_id, version.structure_revision_id, version.parent_version_id, Jsonb(json.loads(version.document_json)), version.checksum, version.audit.actor, version.audit.reason))
        except UniqueViolation:
            raise ApplicationError("VERSION_IMMUTABLE", "Версия уже принята. Создайте новую редакцию.", 409) from None


class PostgresVersionReader:
    def __init__(self, db):
        self.db = db

    def list(self):
        with self.db.connection() as conn:
            return conn.execute("SELECT version_id,resume_id,candidate_id,accepted_at,actor,reason,checksum,body FROM resume_versions ORDER BY accepted_at DESC,version_id").fetchall()

    def get(self, version_id):
        with self.db.connection() as conn:
            row = conn.execute("SELECT * FROM resume_versions WHERE version_id=%s", (version_id,)).fetchone()
        if not row:
            raise ApplicationError("VERSION_NOT_FOUND", "Версия не найдена.", 404)
        return row

    def parent_identity(self, version_id):
        with self.db.connection() as conn:
            row = conn.execute("SELECT resume_id,candidate_id FROM resume_versions WHERE version_id=%s", (version_id,)).fetchone()
        return (str(row["resume_id"]), str(row["candidate_id"])) if row else None
