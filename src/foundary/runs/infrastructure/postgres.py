"""Запись снимка/артефакта и отдельное чтение неизменяемого контекста."""

import json
from psycopg.types.json import Jsonb
from foundary.common import ApplicationError


class PostgresSnapshotWriter:
    def __init__(self, db):
        self.db = db

    def append(self, snapshot):
        with self.db.connection(write=True) as conn:
            conn.execute("INSERT INTO run_snapshots(snapshot_id,operation_id,body,checksum,actor,reason,managed_executor) VALUES (%s,%s,%s,%s,%s,%s,%s)", (snapshot.snapshot_id, snapshot.operation_id, Jsonb(json.loads(snapshot.body_json)), snapshot.checksum, snapshot.audit.actor, snapshot.audit.reason, snapshot.managed_executor))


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
            artifacts = conn.execute("""
                SELECT artifact_id,snapshot_id,kind,body,checksum,actor,reason,created_at
                FROM run_artifacts WHERE snapshot_id=%(snapshot)s
                UNION ALL
                SELECT r.result_id,o.snapshot_id,'result',r.body,r.checksum,a.worker_id,'Ответ этапа',r.created_at
                FROM run_results r JOIN run_attempts a ON r.result_id=a.attempt_id
                JOIN run_stages s USING (stage_id) JOIN run_operations o USING (operation_id)
                WHERE o.snapshot_id=%(snapshot)s
                UNION ALL
                SELECT d.decision_id,o.snapshot_id,'decision',d.body,d.request_hash,
                       d.body->>'actor',d.body->>'reason',d.created_at
                FROM run_decisions d JOIN run_operations o USING (operation_id)
                WHERE o.snapshot_id=%(snapshot)s
                ORDER BY created_at,artifact_id
                """, {"snapshot": snapshot_id}).fetchall()
        if not snapshot:
            raise ApplicationError("SNAPSHOT_NOT_FOUND", "Контекст запуска не найден.", 404)
        return {"snapshot": snapshot, "artifacts": artifacts}

    def unavailable_references(self):
        with self.db.connection() as conn:
            return conn.execute("SELECT source_table,source_key,field,source_version_label,status,reason FROM legacy_unavailable_references ORDER BY source_table,source_key,field").fetchall()
