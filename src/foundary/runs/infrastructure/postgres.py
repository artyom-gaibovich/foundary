"""Запись снимка/артефакта и отдельное чтение неизменяемого контекста."""

import json
from psycopg.types.json import Jsonb
from foundary.common import ApplicationError


class PostgresSnapshotWriter:
    def __init__(self, db):
        self.db = db

    def append(self, snapshot):
        with self.db.connection(write=True) as conn:
            conn.execute("INSERT INTO run_snapshots(snapshot_id,operation_id,body,checksum,actor,reason) VALUES (%s,%s,%s,%s,%s,%s)", (snapshot.snapshot_id, snapshot.operation_id, Jsonb(json.loads(snapshot.body_json)), snapshot.checksum, snapshot.audit.actor, snapshot.audit.reason))


class PostgresArtifactWriter:
    def __init__(self, db):
        self.db = db

    def append(self, artifact):
        with self.db.connection(write=True) as conn:
            conn.execute("INSERT INTO run_artifacts(artifact_id,snapshot_id,kind,body,checksum,actor,reason) VALUES (%s,%s,%s,%s,%s,%s,%s)", (artifact.artifact_id, artifact.snapshot_id, artifact.kind, Jsonb(json.loads(artifact.body_json)), artifact.checksum, artifact.audit.actor, artifact.audit.reason))


class PostgresRunReader:
    def __init__(self, db):
        self.db = db

    def context(self, snapshot_id):
        with self.db.connection() as conn:
            snapshot = conn.execute("SELECT * FROM run_snapshots WHERE snapshot_id=%s", (snapshot_id,)).fetchone()
            artifacts = conn.execute("SELECT * FROM run_artifacts WHERE snapshot_id=%s ORDER BY created_at,artifact_id", (snapshot_id,)).fetchall()
        if not snapshot:
            raise ApplicationError("SNAPSHOT_NOT_FOUND", "Контекст запуска не найден.", 404)
        return {"snapshot": snapshot, "artifacts": artifacts}

    def unavailable_references(self):
        with self.db.connection() as conn:
            return conn.execute("SELECT source_table,source_key,field,source_version_label,status,reason FROM legacy_unavailable_references ORDER BY source_table,source_key,field").fetchall()
