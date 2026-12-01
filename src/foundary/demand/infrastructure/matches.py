"""Хранение очереди оценок, ленты и доставки."""

from contextlib import contextmanager
from datetime import datetime, timezone

from psycopg.types.json import Jsonb

from foundary.common import ApplicationError, new_id


class MatchStore:
    def __init__(self, db):
        self.db = db

    @contextmanager
    def worker_lock(self):
        with self.db.connection() as conn:
            locked = conn.execute("SELECT pg_try_advisory_lock(43600918) AS locked").fetchone()["locked"]
            conn.commit()
            yield locked

    def subscriptions(self, *, at=None, selection_id=None):
        with self.db.connection() as conn:
            if at is None:
                return conn.execute("""
                    SELECT id, version_id, selection_id, connection_id, name, goal,
                           required_terms, enabled, active_since, revision
                    FROM vacancy_match_subscriptions
                    WHERE deleted_at IS NULL AND (%s::uuid IS NULL OR selection_id=%s)
                    ORDER BY name, id
                    """, (selection_id, selection_id)).fetchall()
            return conn.execute("""
                SELECT * FROM vacancy_match_subscriptions
                WHERE deleted_at IS NULL AND enabled AND active_since <= %s ORDER BY id
                """, (at,)).fetchall()

    def save(self, value, identity=None):
        fields = [value[key] for key in ("version_id", "selection_id", "connection_id", "name",
                                         "goal", "required_terms", "enabled")]
        with self.db.connection(write=True) as conn:
            if identity is None:
                return conn.execute("""
                    INSERT INTO vacancy_match_subscriptions
                    (id, version_id, selection_id, connection_id, name, goal, required_terms, enabled)
                    VALUES (%s, %s, %s, %s, %s, %s, %s, %s)
                    RETURNING id, version_id, selection_id, connection_id, name, goal,
                              required_terms, enabled, active_since, revision
                    """, (new_id(), *fields)).fetchone()
            row = conn.execute("""
                UPDATE vacancy_match_subscriptions
                SET version_id=%s, selection_id=%s, connection_id=%s, name=%s, goal=%s,
                    required_terms=%s, enabled=%s, revision=revision+1, active_since=clock_timestamp()
                WHERE id=%s AND revision=%s AND deleted_at IS NULL
                RETURNING id, version_id, selection_id, connection_id, name, goal,
                          required_terms, enabled, active_since, revision
                """, (*fields, identity, value["revision"])).fetchone()
            if row is None:
                self._raise_stale_subscription(conn, identity)
            return row

    def delete(self, identity, revision):
        with self.db.connection(write=True) as conn:
            row = conn.execute("""
                UPDATE vacancy_match_subscriptions
                SET deleted_at=clock_timestamp(), enabled=false, revision=revision+1
                WHERE id=%s AND revision=%s AND deleted_at IS NULL RETURNING id
                """, (identity, revision)).fetchone()
            if row is None:
                self._raise_stale_subscription(conn, identity)

    @staticmethod
    def _raise_stale_subscription(conn, identity):
        if not conn.execute("""
            SELECT 1 FROM vacancy_match_subscriptions WHERE id=%s AND deleted_at IS NULL
            """, (identity,)).fetchone():
            raise ApplicationError("VACANCY_SUBSCRIPTION_NOT_FOUND", "Подписка уже недоступна.", 404)
        raise ApplicationError("VACANCY_SUBSCRIPTION_CONFLICT",
                               "Подписка изменилась. Загрузите актуальную редакцию.", 409)

    def pending_run(self):
        with self.db.connection() as conn:
            return conn.execute("""
                SELECT m.*, c.settings, c.correlation_id
                FROM vacancy_match_runs m JOIN vacancy_collection_runs c USING (run_id)
                WHERE NOT planned ORDER BY ready_at LIMIT 1
                """).fetchone()

    def cards(self, run_id):
        with self.db.connection() as conn:
            return conn.execute("""
                SELECT c.hh_id, c.card, coalesce((
                    SELECT jsonb_object_agg(e.selection_id::text, k.result)
                    FROM vacancy_collection_extractions e JOIN vacancy_extraction_cache k USING (digest)
                    WHERE e.run_id=c.run_id AND e.hh_id=c.hh_id AND e.state='succeeded'
                ), '{}'::jsonb) AS extractions
                FROM vacancy_collection_cards c WHERE c.run_id=%s AND stored AND change <> 'unchanged'
                """, (run_id,)).fetchall()

    def plan(self, run_id, jobs):
        with self.db.connection(write=True) as conn:
            with conn.cursor() as cur:
                cur.executemany("""
                    INSERT INTO vacancy_match_jobs
                    (id, run_id, subscription_id, subscription_revision, hh_id, digest, rank, expires_at, input)
                    SELECT %s,%s,s.id,s.revision,%s,%s,%s,%s,%s
                    FROM vacancy_match_subscriptions s
                    WHERE s.id=%s AND s.revision=%s AND s.deleted_at IS NULL AND s.enabled
                    FOR SHARE OF s
                    ON CONFLICT (subscription_id, subscription_revision, digest) DO NOTHING
                    """, [(new_id(), run_id, hh_id, digest, rank, expires_at, Jsonb(body), subscription_id, revision)
                          for subscription_id, revision, hh_id, digest, rank, expires_at, body in jobs])
            conn.execute("UPDATE vacancy_match_runs SET planned=true WHERE run_id=%s", (run_id,))

    def claim(self, now=None):
        now = now or datetime.now(timezone.utc)
        day = now.astimezone(timezone.utc).date()
        with self.db.connection(write=True) as conn:
            conn.execute("""
                UPDATE vacancy_match_jobs j SET state='failed', error_code='VACANCY_MATCH_OBSOLETE'
                FROM vacancy_match_subscriptions s
                WHERE s.id=j.subscription_id AND j.state='pending'
                AND (j.expires_at < %s OR s.deleted_at IS NOT NULL OR NOT s.enabled
                     OR s.revision <> j.subscription_revision)
                """, (now,))
            row = conn.execute("""
                WITH spent AS (
                    SELECT subscription_id, count(*) AS count FROM vacancy_match_attempts
                    WHERE day=%s GROUP BY subscription_id
                )
                SELECT j.*, s.version_id, s.name, r.body AS cached, m.ready_at, c.correlation_id
                FROM vacancy_match_jobs j JOIN vacancy_match_subscriptions s ON s.id=j.subscription_id
                JOIN vacancy_match_runs m USING (run_id) JOIN vacancy_collection_runs c USING (run_id)
                LEFT JOIN vacancy_match_results r USING (digest)
                LEFT JOIN spent b ON b.subscription_id=j.subscription_id
                WHERE j.state='pending' AND j.available_at <= %s AND s.deleted_at IS NULL
                  AND s.enabled AND s.revision=j.subscription_revision
                AND (r.body IS NOT NULL OR (coalesce(b.count,0) < 10 AND coalesce((SELECT sum(count) FROM spent),0) < 100))
                ORDER BY j.rank DESC, m.ready_at, j.hh_id, j.id LIMIT 1 FOR SHARE OF s
                """, (day, now)).fetchone()
            if row and row["cached"] is None:
                conn.execute("""
                    INSERT INTO vacancy_match_attempts (job_id, subscription_id, day) VALUES (%s,%s,%s)
                    """, (row["id"], row["subscription_id"], day))
            return row

    def fail(self, row, code):
        with self.db.connection(write=True) as conn:
            conn.execute("""
                UPDATE vacancy_match_jobs SET error_code=%s,
                    available_at=clock_timestamp() + interval '5 minutes',
                    state=CASE WHEN (SELECT count(*) FROM vacancy_match_attempts WHERE job_id=%s) >= 3
                              THEN 'failed' ELSE 'pending' END
                WHERE id=%s
                """, (code, row["id"], row["id"]))

    def finish(self, row, result):
        with self.db.connection(write=True) as conn:
            conn.execute("INSERT INTO vacancy_match_results VALUES (%s,%s) ON CONFLICT DO NOTHING",
                         (row["digest"], Jsonb(result)))
            conn.execute("UPDATE vacancy_match_jobs SET state='done', error_code=NULL WHERE id=%s", (row["id"],))
            current = conn.execute("SELECT * FROM vacancy_match_subscriptions WHERE id=%s FOR UPDATE",
                                   (row["subscription_id"],)).fetchone()
            if current["deleted_at"] is not None or not current["enabled"] or current["revision"] != row["subscription_revision"]:
                return
            if result["score"] < 75:
                conn.execute("""
                    DELETE FROM vacancy_match_recommendations
                    WHERE hh_id=%s AND subscription_id=%s AND observed_at <= %s
                    """, (row["hh_id"], row["subscription_id"], row["ready_at"]))
                return
            first = conn.execute("""
                INSERT INTO vacancy_match_feed (hh_id, card, run_id) VALUES (%s,%s,%s)
                ON CONFLICT DO NOTHING RETURNING hh_id
                """, (row["hh_id"], Jsonb(row["input"]["card"]), row["run_id"])).fetchone()
            if first:
                conn.execute("""
                    INSERT INTO vacancy_push_deliveries (hh_id, device_id)
                    SELECT %s, id FROM vacancy_push_devices
                    """, (row["hh_id"],))
            else:
                conn.execute("""
                    UPDATE vacancy_match_feed f SET card=%s, run_id=%s, updated_at=clock_timestamp()
                    FROM vacancy_match_runs m WHERE f.hh_id=%s AND f.run_id=m.run_id AND m.ready_at <= %s
                    """, (Jsonb(row["input"]["card"]), row["run_id"], row["hh_id"], row["ready_at"]))
            conn.execute("""
                INSERT INTO vacancy_match_recommendations (hh_id,subscription_id,version_id,name,body,observed_at)
                VALUES (%s,%s,%s,%s,%s,%s) ON CONFLICT (hh_id,subscription_id) DO UPDATE
                SET version_id=excluded.version_id,name=excluded.name,body=excluded.body,observed_at=excluded.observed_at
                WHERE vacancy_match_recommendations.observed_at <= excluded.observed_at
                """, (row["hh_id"], row["subscription_id"], row["version_id"], row["name"],
                      Jsonb(result), row["ready_at"]))

    def feed(self, hh_id=None, *, offset=0):
        with self.db.connection() as conn:
            return conn.execute("""
                SELECT f.*, rec.versions FROM vacancy_match_feed f
                CROSS JOIN LATERAL (
                    SELECT jsonb_agg(jsonb_build_object('version_id', version_id, 'name', name, 'result', body)
                                     ORDER BY (body->>'score')::int DESC, version_id) AS versions
                    FROM (
                        SELECT DISTINCT ON (version_id) version_id, name, body FROM vacancy_match_recommendations
                        WHERE hh_id=f.hh_id ORDER BY version_id, (body->>'score')::int DESC, subscription_id
                    ) AS unique_versions
                ) rec
                WHERE CASE WHEN %s::text IS NULL THEN NOT f.skipped AND rec.versions IS NOT NULL ELSE f.hh_id=%s END
                ORDER BY f.updated_at DESC, f.hh_id LIMIT 50 OFFSET %s
                """, (hh_id, hh_id, offset)).fetchall()

    def skip(self, hh_id):
        with self.db.connection(write=True) as conn:
            conn.execute("UPDATE vacancy_match_feed SET skipped=true WHERE hh_id=%s", (hh_id,))

    def register(self, endpoint, keys):
        with self.db.connection(write=True) as conn:
            return conn.execute("""
                INSERT INTO vacancy_push_devices VALUES (%s,%s,%s) ON CONFLICT (endpoint)
                DO UPDATE SET keys=excluded.keys RETURNING id
                """, (new_id(), endpoint, Jsonb(keys))).fetchone()["id"]

    def device(self, identity):
        with self.db.connection() as conn:
            return conn.execute("SELECT * FROM vacancy_push_devices WHERE id=%s", (identity,)).fetchone()

    def unregister(self, identity):
        with self.db.connection(write=True) as conn:
            conn.execute("DELETE FROM vacancy_push_devices WHERE id=%s", (identity,))

    def delivery(self):
        with self.db.connection() as conn:
            return conn.execute("""
                SELECT d.*, p.endpoint, p.keys, f.run_id, c.correlation_id
                FROM vacancy_push_deliveries d JOIN vacancy_push_devices p ON p.id=d.device_id
                JOIN vacancy_match_feed f USING (hh_id) JOIN vacancy_collection_runs c USING (run_id)
                WHERE NOT d.done AND NOT f.skipped AND d.due_at <= clock_timestamp() AND d.attempts < 4
                ORDER BY d.due_at LIMIT 1
                """).fetchone()

    def advance_delivery(self, row, *, done=False):
        with self.db.connection(write=True) as conn:
            conn.execute("""
                UPDATE vacancy_push_deliveries SET done=%s, attempts=attempts+1,
                    due_at=clock_timestamp()+interval '5 minutes'
                WHERE hh_id=%s AND device_id=%s
                """, (done, row["hh_id"], row["device_id"]))
