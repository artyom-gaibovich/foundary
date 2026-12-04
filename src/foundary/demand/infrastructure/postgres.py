"""Рабочие редакции и неизменяемые снимки спроса в прикладном хранилище."""

from psycopg.types.json import Jsonb
from psycopg.errors import UniqueViolation

from foundary.common import ApplicationError


def conflict():
    return ApplicationError("DEMAND_REVISION_CONFLICT",
                            "Выборка уже изменилась. Откройте её текущую редакцию и повторите действие.", 409)


def selection_conflict():
    return ApplicationError("DEMAND_SELECTION_CONFLICT",
                            "Настройки отбора уже изменились. Откройте актуальную редакцию.", 409)


class PostgresDemandStore:
    def __init__(self, db, prompts=None):
        self.db = db
        self.prompts = prompts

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

    def write(self, workspace_id, expected_revision, body, *, selection_revision=None):
        with self.db.connection(write=True) as conn:
            if selection_revision is not None:
                current = conn.execute("""
                    SELECT revision FROM demand_selections WHERE selection_id = %s FOR SHARE
                    """, (workspace_id,)).fetchone()
                if current is None or current["revision"] != selection_revision:
                    raise selection_conflict()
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

    def snapshots(self, workspace_id):
        with self.db.connection() as conn:
            return conn.execute("""
                SELECT snapshot_id, revision, created_at FROM demand_snapshots
                WHERE workspace_id = %s ORDER BY revision DESC
                """, (workspace_id,)).fetchall()

    def selections(self):
        with self.db.connection() as conn:
            return conn.execute("""
                SELECT selection_id, name, revision, updated_at,
                       coalesce((body->>'auto_extract')::boolean, false) AS auto_extract
                FROM demand_selections
                ORDER BY lower(name), selection_id
                """).fetchall()

    def selection(self, selection_id):
        with self.db.connection() as conn:
            result = conn.execute("SELECT * FROM demand_selections WHERE selection_id = %s",
                                  (selection_id,)).fetchone()
        if result is None:
            raise ApplicationError("DEMAND_SELECTION_NOT_FOUND", "Настройки отбора не найдены.", 404)
        return result

    def save_selection(self, selection_id, name, revision, body):
        try:
            with self.db.connection(write=True) as conn:
                if self.prompts is not None:
                    self.prompts.check_selection(conn, selection_id, body["filters"]["prompt_id"], body["auto_extract"])
                if revision == 0:
                    result = conn.execute("""
                        INSERT INTO demand_selections (selection_id, name, revision, body)
                        VALUES (%s, %s, 1, %s) RETURNING *
                        """, (selection_id, name, Jsonb(body))).fetchone()
                else:
                    result = conn.execute("""
                        UPDATE demand_selections
                        SET name = %s, body = %s, revision = revision + 1, updated_at = clock_timestamp()
                        WHERE selection_id = %s AND revision = %s RETURNING *
                        """, (name, Jsonb(body), selection_id, revision)).fetchone()
                if result is None:
                    raise selection_conflict()
        except UniqueViolation as error:
            raise ApplicationError("DEMAND_SELECTION_NAME_TAKEN", "Настройка с таким именем уже есть.", 409) from error
        return result
