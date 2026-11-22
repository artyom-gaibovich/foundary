"""Раздельные реализации записи и чтения целой версии."""

import json
from psycopg.errors import UniqueViolation
from psycopg.types.json import Jsonb
from foundary.common import ApplicationError
from foundary.resumes.infrastructure.admission import refuse_direct_source_acceptance


class PostgresVersionWriter:
    def __init__(self, db):
        self.db = db

    def append(self, version):
        try:
            with self.db.connection(write=True) as conn:
                refuse_direct_source_acceptance(conn, version)
                self.insert(conn, version)
        except UniqueViolation:
            raise ApplicationError("VERSION_IMMUTABLE", "Версия уже принята. Создайте новую редакцию.", 409) from None

    def append_from_result(self, version, operation_id, decision_id, request_hash):
        try:
            with self.db.connection(write=True) as conn:
                key = f"resume-acceptance/{operation_id}/{decision_id}"
                conn.execute("SELECT pg_advisory_xact_lock(hashtextextended(%s,0))", (key,))
                receipt = conn.execute("""
                    SELECT version_id, request_hash FROM resume_acceptance_receipts
                    WHERE operation_id=%s AND decision_id=%s
                    """, (operation_id, decision_id)).fetchone()
                if receipt:
                    if receipt["request_hash"] != request_hash:
                        raise ApplicationError("REQUEST_MISMATCH", "Решение уже сохранило версию с другим содержимым.", 409)
                    return str(receipt["version_id"])
                self.insert(conn, version)
                conn.execute("""
                    INSERT INTO resume_acceptance_receipts(operation_id,decision_id,request_hash,version_id)
                    VALUES (%s,%s,%s,%s)
                    """, (operation_id, decision_id, request_hash, version.version_id))
                return version.version_id
        except UniqueViolation:
            raise ApplicationError("VERSION_IMMUTABLE", "Идентификатор версии уже занят.", 409) from None

    @staticmethod
    def insert(conn, version):
        conn.execute("""
            INSERT INTO resume_versions(version_id,resume_id,candidate_id,structure_revision_id,parent_version_id,
                                        body,checksum,actor,reason)
            VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s)
            """, (version.version_id, version.resume_id, version.candidate_id, version.structure_revision_id,
                  version.parent_version_id, Jsonb(json.loads(version.document_json)), version.checksum,
                  version.audit.actor, version.audit.reason))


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
