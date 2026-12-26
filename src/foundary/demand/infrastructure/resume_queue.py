"""Очередь сбора резюме и сохранение результата каждой карточки в общей транзакции."""

from datetime import datetime, time, timezone

from psycopg.types.json import Jsonb

from foundary.common import ApplicationError
from foundary.demand.domain.collection import next_collection_at
from foundary.demand.infrastructure.collection_store import CollectionQueue
from foundary.runtime_logging import current_correlation_id, write_event

COUNTS = """
    SELECT count(*) FILTER (WHERE change = 'new') AS new,
           count(*) FILTER (WHERE change = 'updated') AS updated,
           count(*) FILTER (WHERE change = 'unchanged') AS unchanged
    FROM resume_collection_cards WHERE run_id = r.run_id
"""
RUN_FIELDS = """
    r.run_id, r.job_id, r.name, r.trigger, r.state, r.created_at, r.finished_at,
    CASE WHEN r.state = 'queued' THEN
        (SELECT resume_at FROM resume_collection_account WHERE resume_at > clock_timestamp())
    END AS resume_at,
    r.search_total, r.search_available, r.attempts, r.error_code, r.error_message, jsonb_array_length(r.search_ids) AS found,
    jsonb_array_length(r.unavailable_ids) AS unavailable, c.*
"""


class ResumeQueue(CollectionQueue):
    queue = "resume_collection"
    worker_key = 43600907

    def claim(self, *, now=None):
        now = now or datetime.now(timezone.utc)
        with self._connection() as conn:
            waiting = conn.execute(
                "SELECT 1 FROM resume_collection_account WHERE resume_at > %s", (now,)
            ).fetchone()
        if waiting:
            return None
        return super().claim(now=now)

    def pause_until_reset(self, run_id):
        with self._connection(write=True) as conn:
            now = conn.execute("SELECT clock_timestamp() AS now").fetchone()["now"]
            resume_at = next_collection_at(now, time.min, "Europe/Moscow")
            conn.execute("UPDATE resume_collection_account SET resume_at = %s", (resume_at,))
            # Остановка оператором во время загрузки имеет приоритет над повтором.
            return conn.execute("""
                UPDATE resume_collection_runs SET state = 'queued'
                WHERE run_id = %s AND state = 'running'
                """, (run_id,)).rowcount == 1

    def verified(self):
        with self._connection() as conn:
            return conn.execute("SELECT verified FROM resume_collection_account").fetchone()["verified"]

    def set_verified(self, verified):
        with self._connection(write=True) as conn:
            return conn.execute(
                "UPDATE resume_collection_account SET verified = %s RETURNING verified", (verified,)
            ).fetchone()

    def jobs(self):
        with self._connection() as conn:
            return conn.execute(f"""
                SELECT j.*, r.run_id, r.state AS last_state, r.created_at AS last_at,
                       r.found, coalesce(r.unavailable, 0) AS unavailable, c.*
                FROM resume_collection_jobs j
                LEFT JOIN LATERAL (
                    SELECT run_id, state, created_at, jsonb_array_length(search_ids) AS found,
                           jsonb_array_length(unavailable_ids) AS unavailable
                    FROM resume_collection_runs WHERE job_id = j.job_id
                    ORDER BY (state IN ('queued', 'running')) DESC, created_at DESC, run_id DESC LIMIT 1
                ) r ON true
                CROSS JOIN LATERAL ({COUNTS}) c
                ORDER BY lower(j.name), j.job_id
                """).fetchall()

    def runs(self, *, limit=50, offset=0):
        with self._connection() as conn:
            return conn.execute(f"""
                SELECT {RUN_FIELDS} FROM resume_collection_runs r CROSS JOIN LATERAL ({COUNTS}) c
                ORDER BY r.created_at DESC, r.run_id DESC LIMIT %s OFFSET %s
                """, (limit, offset)).fetchall()

    def run(self, run_id):
        with self._connection() as conn:
            row = conn.execute(f"""
                SELECT {RUN_FIELDS}, r.settings, r.correlation_id
                FROM resume_collection_runs r CROSS JOIN LATERAL ({COUNTS}) c WHERE r.run_id = %s
                """, (run_id,)).fetchone()
            if row is None:
                raise ApplicationError("COLLECTION_RUN_NOT_FOUND", "Запуск сбора не найден.", 404)
            return row

    def stop(self, run_id):
        with self._connection(write=True) as conn:
            row = conn.execute("""
                UPDATE resume_collection_runs SET state = 'stopped', finished_at = clock_timestamp()
                WHERE run_id = %s AND state IN ('queued', 'running') RETURNING run_id, correlation_id
                """, (run_id,)).fetchone()
            if row is None:
                if not conn.execute("SELECT 1 FROM resume_collection_runs WHERE run_id = %s", (run_id,)).fetchone():
                    raise ApplicationError("COLLECTION_RUN_NOT_FOUND", "Запуск сбора не найден.", 404)
                raise ApplicationError("COLLECTION_STOP_INVALID", "Запуск уже завершён.", 409)
        write_event("operation.completed", level="INFO", outcome="cancelled", stage=self.queue,
                    request_correlation_id=current_correlation_id(), **row)
        return {**row, "state": "stopped"}

    def retry(self, run_id):
        with self._retry_connection(run_id) as conn:
            row = conn.execute("""
                UPDATE resume_collection_runs
                SET state = 'queued', error_code = NULL, error_message = NULL, finished_at = NULL
                WHERE run_id = %s AND state IN ('failed', 'stopped') RETURNING run_id, correlation_id
                """, (run_id,)).fetchone()
            if row is None:
                raise ApplicationError("COLLECTION_RETRY_INVALID", "Повтор доступен после остановки или ошибки.", 409)
        self._queued(row)
        return row

    def stopped(self, run_id):
        with self._connection() as conn:
            return not conn.execute("""
                SELECT 1 FROM resume_collection_runs WHERE run_id = %s AND state = 'running'
                """, (run_id,)).fetchone()

    def search_result(self, run_id, hh_ids, counts=None):
        total, available = counts or (len(hh_ids), len(hh_ids))
        with self._connection(write=True) as conn:
            return conn.execute("""
                UPDATE resume_collection_runs SET search_ids = %s, search_total = %s, search_available = %s WHERE run_id = %s AND state = 'running'
                """, (Jsonb(hh_ids), total, available, run_id)).rowcount == 1

    def stored_ids(self, run_id):
        with self._connection() as conn:
            return {row["hh_id"] for row in conn.execute(
                "SELECT hh_id FROM resume_collection_cards WHERE run_id = %s", (run_id,)
            )}

    def save_card(self, run_id, hh_id, card, catalog):
        with self._connection(write=True) as conn:
            # Остановка и запись карточки сериализованы. Сетевой запрос уже завершён.
            if not conn.execute("""
                SELECT 1 FROM resume_collection_runs WHERE run_id = %s AND state = 'running' FOR UPDATE
                """, (run_id,)).fetchone():
                return False
            if card is None:
                catalog.unavailable(conn, run_id, hh_id)
                conn.execute("""
                    UPDATE resume_collection_runs SET unavailable_ids = unavailable_ids || %s WHERE run_id = %s
                    """, (Jsonb([hh_id]), run_id))
            else:
                change = catalog.save(conn, run_id, hh_id, card)
                conn.execute("""
                    INSERT INTO resume_collection_cards (run_id, hh_id, change) VALUES (%s, %s, %s)
                    """, (run_id, hh_id, change))
            return True

    def finish(self, run_id, error=None):
        with self._connection(write=True) as conn:
            return conn.execute("""
                UPDATE resume_collection_runs
                SET state = %s, error_code = %s, error_message = %s, finished_at = clock_timestamp()
                WHERE run_id = %s AND state = 'running'
                """, ("failed" if error else "succeeded", error.code if error else None,
                      error.message if error else None, run_id)).rowcount == 1
