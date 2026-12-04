"""Очередь и история ручного извлечения в PostgreSQL."""

from contextlib import contextmanager

from psycopg.types.json import Jsonb

from foundary.common import ApplicationError, new_id
from foundary.demand.infrastructure.extraction_prompts import lock_extraction_prompts
from foundary.demand.infrastructure.postgres import conflict, selection_conflict
from foundary.runtime_logging import current_correlation_id

WORKER_LOCK = 43600905
SUMMARY = """
    SELECT r.run_id, r.workspace_id, r.workspace_revision, r.correlation_id, r.state, r.attempts,
           r.created_at, r.finished_at, r.error_code, r.error_message,
           (r.prompt->>'id')::bigint AS prompt_id, r.prompt->>'name' AS prompt_name,
           r.connection->>'name' AS connection_name, r.connection->>'model' AS model,
           count(i.card_id) AS total, count(*) FILTER (WHERE i.state = 'succeeded') AS succeeded,
           count(*) FILTER (WHERE i.state = 'failed') AS failed,
           count(*) FILTER (WHERE i.state = 'superseded') AS superseded
    FROM vacancy_extraction_runs r LEFT JOIN vacancy_extraction_items i USING (run_id)
"""


def run_missing():
    return ApplicationError("DEMAND_EXTRACTION_NOT_FOUND", "Запуск извлечения не найден.", 404)


class PostgresManualExtractionStore:
    def __init__(self, db):
        self.db = db

    def confirmed(self, run_id, digest):
        with self.db.connection() as conn:
            return self._confirmed(conn, run_id, digest)

    @staticmethod
    def _confirmed(conn, run_id, digest):
        row = conn.execute("""
            SELECT run_id, correlation_id, request_digest FROM vacancy_extraction_runs WHERE run_id = %s
            """, (run_id,)).fetchone()
        if row is not None and row.pop("request_digest") != digest:
            raise ApplicationError("DEMAND_EXTRACTION_REQUEST_CONFLICT", "Это подтверждение уже относится к другому запуску.", 409)
        return row

    def enqueue(self, run_id, workspace_id, revision, digest, prepare):
        with self.db.connection(write=True) as conn:
            conn.execute("SELECT pg_advisory_xact_lock(hashtextextended(%s, 0))", (f"vacancy-extraction-run:{run_id}",))
            previous = self._confirmed(conn, run_id, digest)
            if previous is not None:
                return previous, False
            lock_extraction_prompts(conn, shared=True)
            selection, prompt, connection, items = prepare()
            # Порядок блокировок совпадает с пересчётом именованной выборки.
            if selection:
                current = conn.execute("""
                    SELECT revision FROM demand_selections WHERE selection_id = %s FOR SHARE
                    """, (selection["id"],)).fetchone()
                if current is None or current["revision"] != selection["revision"]:
                    raise selection_conflict()
            workspace = conn.execute("""
                SELECT revision FROM demand_workspaces WHERE workspace_id = %s FOR SHARE
                """, (workspace_id,)).fetchone()
            if workspace is None or workspace["revision"] != revision:
                raise conflict()
            run = conn.execute("""
                INSERT INTO vacancy_extraction_runs
                    (run_id, workspace_id, workspace_revision, request_digest, correlation_id, prompt, connection)
                VALUES (%s, %s, %s, %s, %s, %s, %s) RETURNING run_id, correlation_id
                """, (run_id, workspace_id, revision, digest, current_correlation_id() or new_id(),
                      Jsonb(prompt), Jsonb(connection))).fetchone()
            with conn.cursor() as cursor:
                cursor.executemany("""
                    INSERT INTO vacancy_extraction_items (run_id, card_id, card, digest) VALUES (%s, %s, %s, %s)
                    """, [(run_id, card_id, Jsonb(card), card_digest) for card_id, card, card_digest in items])
            return run, True

    def runs(self, workspace_id, limit, offset):
        with self.db.connection() as conn:
            return conn.execute(SUMMARY + """
                WHERE r.workspace_id = %s GROUP BY r.run_id
                ORDER BY (r.state IN ('queued', 'running')) DESC, r.created_at DESC, r.run_id DESC LIMIT %s OFFSET %s
                """, (workspace_id, limit, offset)).fetchall()

    def run(self, workspace_id, run_id):
        with self.db.connection() as conn, conn.transaction():
            conn.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY")
            run = conn.execute(SUMMARY + """
                WHERE r.workspace_id = %s AND r.run_id = %s GROUP BY r.run_id
                """, (workspace_id, run_id)).fetchone()
            if run is None:
                raise run_missing()
            run["items"] = conn.execute("""
                SELECT card_id::text AS vacancy_key, card->>'vacancy_id' AS vacancy_id, card->>'title' AS title,
                       state, error_code, error_message
                FROM vacancy_extraction_items WHERE run_id = %s ORDER BY card_id
                """, (run_id,)).fetchall()
            return run

    def retry(self, workspace_id, run_id):
        with self.db.connection(write=True) as conn:
            row = conn.execute("""
                SELECT state, run_id, correlation_id FROM vacancy_extraction_runs
                WHERE workspace_id = %s AND run_id = %s FOR UPDATE
                """, (workspace_id, run_id)).fetchone()
            if row is None:
                raise run_missing()
            if row.pop("state") != "failed":
                raise ApplicationError("DEMAND_EXTRACTION_RETRY_INVALID", "Повтор доступен для запуска с ошибкой.", 409)
            conn.execute("""
                UPDATE vacancy_extraction_runs SET state = 'queued', error_code = NULL,
                    error_message = NULL, finished_at = NULL WHERE run_id = %s
                """, (run_id,))
            conn.execute("""
                UPDATE vacancy_extraction_items SET state = 'queued', error_code = NULL, error_message = NULL
                WHERE run_id = %s AND state = 'failed'
                """, (run_id,))
            return row

    @contextmanager
    def worker_lock(self):
        with self.db.connection() as conn:
            row = conn.execute("SELECT pg_try_advisory_lock(%s) AS locked", (WORKER_LOCK,)).fetchone()
            conn.commit()
            yield row["locked"]

    def claim(self):
        with self.db.connection(write=True) as conn:
            return conn.execute("""
                UPDATE vacancy_extraction_runs SET state = 'running', attempts = attempts + 1
                WHERE run_id = (
                    SELECT run_id FROM vacancy_extraction_runs WHERE state IN ('queued', 'running')
                    ORDER BY (state = 'running') DESC, created_at, run_id LIMIT 1
                ) RETURNING run_id, correlation_id, prompt, connection, attempts
                """).fetchone()

    def pending(self, run_id):
        with self.db.connection() as conn:
            return conn.execute("""
                SELECT card_id, card, digest, publication_order FROM vacancy_extraction_items
                WHERE run_id = %s AND state = 'queued' ORDER BY card_id
                """, (run_id,)).fetchall()

    def finish_item(self, run_id, card_id, state, error=None):
        with self.db.connection(write=True) as conn:
            conn.execute("""
                UPDATE vacancy_extraction_items SET state = %s, error_code = %s, error_message = %s
                WHERE run_id = %s AND card_id = %s AND state = 'queued'
                """, (state, error.code if error else None, error.message if error else None, run_id, card_id))

    def has_errors(self, run_id):
        with self.db.connection() as conn:
            return conn.execute("""
                SELECT 1 FROM vacancy_extraction_items WHERE run_id = %s AND state = 'failed' LIMIT 1
                """, (run_id,)).fetchone() is not None

    def finish(self, run_id, error=None):
        with self.db.connection(write=True) as conn:
            conn.execute("""
                UPDATE vacancy_extraction_runs SET state = %s, error_code = %s, error_message = %s,
                    finished_at = clock_timestamp() WHERE run_id = %s AND state = 'running'
                """, ("failed" if error else "succeeded", error.code if error else None,
                      error.message if error else None, run_id))
