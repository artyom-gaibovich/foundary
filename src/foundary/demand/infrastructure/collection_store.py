"""Задания, очередь и контрольные точки сбора в PostgreSQL."""

from contextlib import contextmanager
from contextvars import ContextVar
from datetime import datetime, timezone

from psycopg.types.json import Jsonb

from foundary.common import ApplicationError, new_id
from foundary.demand.domain.collection import next_collection_at
from foundary.demand.infrastructure.extraction_prompts import lock_extraction_prompts
from foundary.runtime_logging import current_correlation_id, write_event

WORKER_LOCK = 43600903
COUNTS = """
    SELECT count(*) FILTER (WHERE stored AND change = 'new') AS new,
           count(*) FILTER (WHERE stored AND change = 'updated') AS updated,
           count(*) FILTER (WHERE stored AND change = 'unchanged') AS unchanged
    FROM vacancy_collection_cards WHERE run_id = r.run_id
"""


class CollectionQueue:
    """Общая очередь. Имена таблиц и ключ блокировки задаёт только класс хранилища."""

    queue: str
    worker_key: int

    def __init__(self, db):
        self.db = db
        self._worker_session = ContextVar("collection_worker_session", default=None)

    @contextmanager
    def _connection(self, *, write=False):
        session = self._worker_session.get()
        if session is None:
            with self.db.connection(write=write) as conn:
                yield conn
        else:
            with session.transaction():
                if write:
                    self.db.write_barrier(session)
                yield session

    def save_job(self, name, settings, clock, zone, enabled, *, job_id=None, revision=0):
        with self._connection(write=True) as conn:
            now = conn.execute("SELECT clock_timestamp() AS now").fetchone()["now"]
            next_at = next_collection_at(now, clock, zone) if enabled else None
            if job_id is None:
                return conn.execute(f"""
                    INSERT INTO {self.queue}_jobs (job_id, name, settings, local_time, timezone, enabled, next_at)
                    VALUES (%s, %s, %s, %s, %s, %s, %s) RETURNING *
                    """, (new_id(), name, Jsonb(settings), clock, zone, enabled, next_at)).fetchone()
            row = conn.execute(f"""
                UPDATE {self.queue}_jobs
                SET name = %s, settings = %s, local_time = %s, timezone = %s, enabled = %s,
                    next_at = CASE WHEN (local_time, timezone, enabled) = (%s, %s, %s) THEN next_at ELSE %s END,
                    revision = revision + 1
                WHERE job_id = %s AND revision = %s RETURNING *
                """, (name, Jsonb(settings), clock, zone, enabled, clock, zone, enabled, next_at, job_id, revision)).fetchone()
            if row is None:
                raise ApplicationError("COLLECTION_JOB_CONFLICT", "Задание изменилось. Обновите список.", 409)
            return row

    def enqueue(self, *, job_id=None, settings=None):
        with self._connection(write=True) as conn:
            if job_id is None:
                row = self._enqueue(conn, None, "Разовый сбор", settings, "once")
            else:
                job = conn.execute(f"SELECT * FROM {self.queue}_jobs WHERE job_id = %s FOR UPDATE", (job_id,)).fetchone()
                if job is None:
                    raise ApplicationError("COLLECTION_JOB_NOT_FOUND", "Задание сбора не найдено.", 404)
                row = self._enqueue(conn, job_id, job["name"], job["settings"], "manual")

        self._queued(row)
        return row

    def _queued(self, row):
        request_id = current_correlation_id()
        write_event("operation.queued", level="INFO", outcome="queued", stage=self.queue,
                    request_correlation_id=request_id if str(row["correlation_id"]) != request_id else None, **row)

    def _enqueue(self, conn, job_id, name, settings, trigger):
        correlation = (current_correlation_id() if trigger != "scheduled" else None) or new_id()
        row = conn.execute(f"""
            INSERT INTO {self.queue}_runs (run_id, job_id, name, trigger, correlation_id, settings)
            VALUES (%s, %s, %s, %s, %s, %s) ON CONFLICT DO NOTHING RETURNING run_id, correlation_id
            """, (new_id(), job_id, name, trigger, correlation, Jsonb(settings))).fetchone()
        if row is None and trigger != "scheduled":
            raise ApplicationError("COLLECTION_ALREADY_ACTIVE", "Для задания уже есть активный запуск.", 409)
        return row

    @contextmanager
    def _retry_connection(self, run_id):
        with self._connection(write=True) as conn:
            row = conn.execute(f"SELECT job_id FROM {self.queue}_runs WHERE run_id = %s", (run_id,)).fetchone()
            if row is None:
                raise ApplicationError("COLLECTION_RUN_NOT_FOUND", "Запуск сбора не найден.", 404)
            if row["job_id"]:
                conn.execute(f"SELECT job_id FROM {self.queue}_jobs WHERE job_id = %s FOR UPDATE", (row["job_id"],))
                if conn.execute(f"""
                    SELECT 1 FROM {self.queue}_runs WHERE job_id = %s AND state IN ('queued', 'running')
                    """, (row["job_id"],)).fetchone():
                    raise ApplicationError("COLLECTION_ALREADY_ACTIVE", "Для задания уже есть активный запуск.", 409)
            yield conn

    @contextmanager
    def worker_lock(self):
        with self.db.connection() as conn:
            acquired = conn.execute("SELECT pg_try_advisory_lock(%s) AS acquired", (self.worker_key,)).fetchone()["acquired"]
            conn.commit()
            if not acquired:
                yield False
                return
            token = self._worker_session.set(conn)
            try:
                yield True
            finally:
                self._worker_session.reset(token)

    def claim(self, *, now=None):
        with self._connection(write=True) as conn:
            now = now or datetime.now(timezone.utc)
            due = conn.execute(f"""
                SELECT * FROM {self.queue}_jobs WHERE enabled AND next_at <= %s
                ORDER BY next_at, job_id FOR UPDATE
                """, (now,)).fetchall()
            queued = []
            for job in due:
                row = self._enqueue(conn, job["job_id"], job["name"], job["settings"], "scheduled")
                if row:
                    queued.append(row)
                conn.execute(f"""
                    UPDATE {self.queue}_jobs SET next_at = %s WHERE job_id = %s
                    """, (next_collection_at(now, job["local_time"], job["timezone"]), job["job_id"]))
            run = conn.execute(f"""
                UPDATE {self.queue}_runs SET state = 'running', attempts = attempts + 1
                WHERE run_id = (
                    SELECT run_id FROM {self.queue}_runs WHERE state IN ('queued', 'running')
                    ORDER BY (state = 'running') DESC, created_at, run_id LIMIT 1 FOR UPDATE
                ) RETURNING *
                """).fetchone()

        for row in queued:
            self._queued(row)
        return run


class PostgresCollectionStore(CollectionQueue):
    queue = "vacancy_collection"
    worker_key = WORKER_LOCK

    def jobs(self):
        with self._connection() as conn:
            return conn.execute(f"""
                SELECT j.*, r.run_id, r.state AS last_state, c.*
                FROM vacancy_collection_jobs j
                LEFT JOIN LATERAL (
                    SELECT run_id, state FROM vacancy_collection_runs WHERE job_id = j.job_id
                    ORDER BY created_at DESC LIMIT 1
                ) r ON true
                LEFT JOIN LATERAL ({COUNTS}) c ON true
                ORDER BY lower(j.name), j.job_id
                """).fetchall()

    def runs(self, *, limit=50, offset=0):
        with self._connection() as conn:
            return conn.execute(f"""
                SELECT r.run_id, r.job_id, r.name, r.trigger, r.state, r.collection_state,
                       r.extraction_state, r.created_at, r.finished_at, c.*
                FROM vacancy_collection_runs r CROSS JOIN LATERAL ({COUNTS}) c
                ORDER BY r.created_at DESC, r.run_id DESC LIMIT %s OFFSET %s
                """, (limit, offset)).fetchall()

    def run(self, run_id):
        with self._connection() as conn:
            row = conn.execute(f"""
                SELECT r.run_id, r.job_id, r.name, r.trigger, r.state, r.collection_state,
                       r.extraction_state, r.created_at, r.finished_at, r.correlation_id, r.attempts,
                       r.settings, r.error_code, r.error_message, r.unavailable_ids,
                       jsonb_array_length(r.search_ids) AS found, c.*
                FROM vacancy_collection_runs r CROSS JOIN LATERAL ({COUNTS}) c WHERE r.run_id = %s
                """, (run_id,)).fetchone()
            if row is None:
                raise ApplicationError("COLLECTION_RUN_NOT_FOUND", "Запуск сбора не найден.", 404)
            row["cards"] = conn.execute("""
                SELECT hh_id, card->>'title' AS title, card->>'published_at' AS published_at, change
                FROM vacancy_collection_cards WHERE run_id = %s AND stored ORDER BY hh_id
                """, (run_id,)).fetchall()
            row["extractions"] = conn.execute("""
                SELECT e.hh_id, e.selection_id, d->>'name' AS name, d->'prompt'->>'id' AS prompt_id,
                       e.state, e.error_code, e.error_message
                FROM vacancy_collection_extractions e
                JOIN vacancy_collection_runs r USING (run_id)
                CROSS JOIN LATERAL jsonb_array_elements(r.directions) AS d
                WHERE e.run_id = %s AND d->>'selection_id' = e.selection_id::text
                ORDER BY e.hh_id, name
                """, (run_id,)).fetchall()
        return row

    def retry(self, run_id):
        with self._retry_connection(run_id) as conn:
            result = conn.execute("""
                UPDATE vacancy_collection_runs
                SET state = 'queued', error_code = NULL, error_message = NULL, finished_at = NULL,
                    collection_state = CASE WHEN collection_state = 'failed' THEN 'queued' ELSE collection_state END,
                    extraction_state = CASE WHEN extraction_state = 'failed' THEN 'queued' ELSE extraction_state END
                WHERE run_id = %s AND state = 'failed' RETURNING run_id, correlation_id
                """, (run_id,)).fetchone()
            if result is None:
                raise ApplicationError("COLLECTION_RETRY_INVALID", "Повтор доступен для запуска с ошибкой.", 409)
            conn.execute("""
                UPDATE vacancy_collection_extractions SET state = 'queued', error_code = NULL, error_message = NULL
                WHERE run_id = %s AND state = 'failed'
                """, (run_id,))
            return result

    def search_result(self, run_id, hh_ids):
        with self._connection(write=True) as conn:
            conn.execute("UPDATE vacancy_collection_runs SET search_ids = %s WHERE run_id = %s",
                         (Jsonb(hh_ids), run_id))

    def card_unavailable(self, run_id, hh_id):
        with self._connection(write=True) as conn:
            conn.execute("""
                UPDATE vacancy_collection_runs SET unavailable_ids = unavailable_ids || %s WHERE run_id = %s
                """, (Jsonb([hh_id]), run_id))

    def phase(self, run_id, phase, state):
        column = {"collection": "collection_state", "extraction": "extraction_state"}[phase]
        with self._connection(write=True) as conn:
            conn.execute(f"UPDATE vacancy_collection_runs SET {column} = %s WHERE run_id = %s", (state, run_id))

    def finish(self, run_id, error=None):
        with self._connection(write=True) as conn:
            conn.execute("""
                UPDATE vacancy_collection_runs
                SET state = %s, error_code = %s, error_message = %s, finished_at = clock_timestamp()
                WHERE run_id = %s
                """, ("failed" if error else "succeeded", error.code if error else None,
                      error.message if error else None, run_id))

    def cards(self, run_id):
        with self._connection() as conn:
            rows = conn.execute("""
                SELECT c.*, k.card_id FROM vacancy_collection_cards c
                JOIN vacancy_collection_keys k USING (hh_id) WHERE run_id = %s
                """, (run_id,)).fetchall()
        return {row["hh_id"]: row for row in rows}

    def stage_card(self, run_id, hh_id, card, change, existing_id, catalog_max):
        with self._connection(write=True) as conn:
            row = conn.execute("SELECT card_id FROM vacancy_collection_keys WHERE hh_id = %s", (hh_id,)).fetchone()
            if row is None:
                card_id = existing_id
                if card_id is None:
                    reserved_max = conn.execute("""
                        SELECT coalesce(max(card_id), 0) AS maximum FROM vacancy_collection_keys
                        """).fetchone()["maximum"]
                    card_id = max(catalog_max, reserved_max) + 1
                    if card_id > 4294967295:
                        raise ApplicationError("COLLECTION_KEYS_EXHAUSTED", "Диапазон ключей каталога исчерпан.", 409)
                conn.execute("INSERT INTO vacancy_collection_keys (hh_id, card_id) VALUES (%s, %s)", (hh_id, card_id))
            else:
                card_id = row["card_id"]
            conn.execute("""
                INSERT INTO vacancy_collection_cards (run_id, hh_id, card, change) VALUES (%s, %s, %s, %s)
                """, (run_id, hh_id, Jsonb(card), change))
            return {"card": card, "card_id": card_id, "stored": False}

    def card_stored(self, run_id, hh_id):
        with self._connection(write=True) as conn:
            conn.execute("""
                UPDATE vacancy_collection_cards SET stored = true WHERE run_id = %s AND hh_id = %s
                """, (run_id, hh_id))

    def sample_card_ids(self, run_id):
        with self._connection() as conn:
            row = conn.execute("""
                SELECT collection_state FROM vacancy_collection_runs WHERE run_id = %s
                """, (run_id,)).fetchone()
            if row is None:
                raise ApplicationError("COLLECTION_RUN_NOT_FOUND", "Запуск сбора не найден.", 404)
            if row["collection_state"] != "succeeded":
                raise ApplicationError("COLLECTION_RUN_INCOMPLETE", "Дождитесь завершения сбора.", 409)
            return tuple(int(row["card_id"]) for row in conn.execute("""
                SELECT card_id FROM vacancy_collection_cards JOIN vacancy_collection_keys USING (hh_id)
                WHERE run_id = %s AND stored ORDER BY card_id
                """, (run_id,)).fetchall())

    def plan_extractions(self, run_id, prepare):
        with self._connection(write=True) as conn:
            lock_extraction_prompts(conn, shared=True)
            directions, tasks = prepare()
            conn.execute("UPDATE vacancy_collection_runs SET directions = %s WHERE run_id = %s", (Jsonb(directions), run_id))
            with conn.cursor() as cursor:
                cursor.executemany("""
                    INSERT INTO vacancy_collection_extractions (run_id, hh_id, selection_id, digest)
                    VALUES (%s, %s, %s, %s)
                    """, [(run_id, hh_id, selection_id, digest) for hh_id, selection_id, digest in tasks])
        return directions

    def pending_extractions(self, run_id):
        with self._connection() as conn:
            return conn.execute("""
                SELECT hh_id, selection_id, digest, publication_order FROM vacancy_collection_extractions
                WHERE run_id = %s AND state = 'queued' ORDER BY hh_id, selection_id
                """, (run_id,)).fetchall()

    def cached_extraction(self, digest):
        with self._connection() as conn:
            row = conn.execute("SELECT result FROM vacancy_extraction_cache WHERE digest = %s", (digest,)).fetchone()
        return row["result"] if row else None

    def cache_extraction(self, digest, result):
        with self._connection(write=True) as conn:
            conn.execute("INSERT INTO vacancy_extraction_cache VALUES (%s, %s) ON CONFLICT DO NOTHING",
                         (digest, Jsonb(result)))
            return conn.execute("SELECT result FROM vacancy_extraction_cache WHERE digest = %s",
                                (digest,)).fetchone()["result"]

    def publish_extraction(self, catalog, card_id, prompt_id, result, version, digest, publication_order):
        with self._connection(write=True) as conn:
            conn.execute("SELECT pg_advisory_xact_lock(hashtextextended(%s, 0))",
                         (f"vacancy-extraction:{card_id}:{prompt_id}",))
            return catalog.save_extraction(card_id, prompt_id, result, version, digest, publication_order)

    def extraction_finished(self, run_id, task, error=None):
        with self._connection(write=True) as conn:
            conn.execute("""
                UPDATE vacancy_collection_extractions SET state = %s, error_code = %s, error_message = %s
                WHERE run_id = %s AND hh_id = %s AND selection_id = %s
                """, ("failed" if error else "succeeded", error.code if error else None,
                      error.message if error else None, run_id, task["hh_id"], task["selection_id"]))

    def has_failed_extractions(self, run_id):
        with self._connection() as conn:
            return bool(conn.execute("""
                SELECT 1 FROM vacancy_collection_extractions WHERE run_id = %s AND state = 'failed' LIMIT 1
                """, (run_id,)).fetchone())
