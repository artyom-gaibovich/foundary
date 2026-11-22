"""Рабочие редакции и неизменяемые снимки спроса в прикладном хранилище."""

from psycopg.types.json import Jsonb

from foundary.common import ApplicationError


def conflict():
    return ApplicationError("DEMAND_REVISION_CONFLICT",
                            "Выборка уже изменилась. Откройте её текущую редакцию и повторите действие.", 409)


class PostgresDemandStore:
    def __init__(self, db):
        self.db = db

    def read(self, workspace_id):
        with self.db.connection() as conn:
            result = conn.execute("""
                SELECT w.*, s.snapshot_id
                FROM demand_workspaces w LEFT JOIN demand_snapshots s USING (workspace_id, revision)
                WHERE w.workspace_id = %s
                """, (workspace_id,)).fetchone()
        if result is None:
            raise ApplicationError("DEMAND_WORKSPACE_NOT_FOUND", "Выборка не найдена.", 404)
        return result

    def write(self, workspace_id, expected_revision, body):
        with self.db.connection(write=True) as conn:
            if expected_revision == 0:
                cursor = conn.execute("""
                    INSERT INTO demand_workspaces (workspace_id, revision, body) VALUES (%s, 1, %s)
                    ON CONFLICT DO NOTHING RETURNING *
                    """, (workspace_id, Jsonb(body)))
            else:
                cursor = conn.execute("""
                    UPDATE demand_workspaces SET revision = revision + 1, body = %s, updated_at = now()
                    WHERE workspace_id = %s AND revision = %s RETURNING *
                    """, (Jsonb(body), workspace_id, expected_revision))
            result = cursor.fetchone()
            if result is None:
                raise conflict()
        return {**result, "snapshot_id": None}

    def freeze(self, workspace_id, revision, snapshot_id, body, digest):
        with self.db.connection(write=True) as conn:
            # Фиксация и изменение рабочей версии упорядочены блокировкой одной строки.
            current = conn.execute("""
                SELECT revision FROM demand_workspaces WHERE workspace_id = %s FOR UPDATE
                """, (workspace_id,)).fetchone()
            if current is None or current["revision"] != revision:
                raise conflict()
            conn.execute("""
                INSERT INTO demand_snapshots (snapshot_id, workspace_id, revision, body, checksum)
                VALUES (%s, %s, %s, %s, %s) ON CONFLICT (workspace_id, revision) DO NOTHING
                """, (snapshot_id, workspace_id, revision, Jsonb(body), digest))
            return conn.execute("""
                SELECT * FROM demand_snapshots WHERE workspace_id = %s AND revision = %s
                """, (workspace_id, revision)).fetchone()

    def snapshot(self, snapshot_id):
        with self.db.connection() as conn:
            result = conn.execute("SELECT * FROM demand_snapshots WHERE snapshot_id = %s", (snapshot_id,)).fetchone()
        if result is None:
            raise ApplicationError("DEMAND_SNAPSHOT_NOT_FOUND", "Снимок спроса не найден.", 404)
        return result
