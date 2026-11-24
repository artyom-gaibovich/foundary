"""Транзакционные переходы публикации и журнал результата на PostgreSQL."""

from psycopg.types.json import Jsonb

from foundary.common import ApplicationError
from foundary.employer.domain.publication import approval_hash, approved, assert_confirmed

OVERDUE = "updated_at < clock_timestamp() - interval '5 minutes'"
LOST_RESPONSE = {"code": "HH_RESPONSE_UNKNOWN", "steps": []}
CONFIRMATION = {"content": "content_confirmation", "visibility": "visibility_confirmation"}


def view(row):
    if row.pop("overdue", False) and row["status"] == "sending":
        row["status"] = "unknown"
        row["result"] = LOST_RESPONSE
    return row


class PostgresPublicationReader:
    def __init__(self, db):
        self.db = db

    def get(self, plan_id):
        with self.db.connection() as conn:
            return view(read_plan(conn, plan_id))

    def history(self, version_id):
        with self.db.connection() as conn:
            rows = conn.execute(f"""
                SELECT *, {OVERDUE} AS overdue FROM hh_publications WHERE version_id=%s
                ORDER BY created_at DESC, plan_id
                """, (version_id,)).fetchall()
        return [view(row) for row in rows]


def read_plan(conn, plan_id, *, lock=False):
    row = conn.execute(f"SELECT *, {OVERDUE} AS overdue FROM hh_publications WHERE plan_id=%s"
                       + (" FOR UPDATE" if lock else ""), (plan_id,)).fetchone()
    if row is None:
        raise ApplicationError("HH_PLAN_NOT_FOUND", "План публикации не найден.", 404)
    return row


def publication_busy():
    return ApplicationError("HH_RESULT_PENDING", "По этому резюме hh сначала нужно сверить предыдущую отправку.", 409)


class PostgresPublicationWriter:
    def __init__(self, db):
        self.db = db

    def prepare(self, plan_id, resume_id, body, digest):
        with self.db.connection(write=True) as conn:
            self._lock(conn, f"publication/resume/{resume_id}")
            current = conn.execute("""
                SELECT * FROM hh_publications WHERE resume_id=%s AND status='draft' FOR UPDATE
                """, (resume_id,)).fetchone()
            if current and current["fingerprint"] == digest:
                return current
            if current:
                conn.execute("""
                    UPDATE hh_publications SET status='superseded', content_confirmation=NULL,
                           visibility_confirmation=NULL, updated_at=clock_timestamp() WHERE plan_id=%s
                    """, (current["plan_id"],))
            return conn.execute("""
                INSERT INTO hh_publications(plan_id,resume_id,version_id,target,fingerprint,body)
                VALUES (%s,%s,%s,%s,%s,%s) RETURNING *
                """, (plan_id, resume_id, body["version_id"], body["target"], digest, Jsonb(body))).fetchone()

    def confirm(self, plan_id, digest, kind):
        with self.db.connection(write=True) as conn:
            row = read_plan(conn, plan_id, lock=True)
            approved(row, digest)
            column = CONFIRMATION[kind]
            return conn.execute(f"""
                UPDATE hh_publications SET {column}=%s, updated_at=clock_timestamp() WHERE plan_id=%s RETURNING *
                """, (approval_hash(row, kind), plan_id)).fetchone()

    def cancel(self, plan_id):
        with self.db.connection(write=True) as conn:
            row = read_plan(conn, plan_id, lock=True)
            if row["status"] == "cancelled":
                return view(row)
            if row["status"] != "draft":
                raise ApplicationError("HH_PLAN_CLOSED", "Отменить можно план до начала отправки.", 409)
            return conn.execute("""
                UPDATE hh_publications SET status='cancelled', content_confirmation=NULL,
                       visibility_confirmation=NULL, updated_at=clock_timestamp() WHERE plan_id=%s RETURNING *
                """, (plan_id,)).fetchone()

    def start(self, plan_id, digest):
        with self.db.connection(write=True) as conn:
            row = read_plan(conn, plan_id, lock=True)
            assert_confirmed(row, digest)
            self._lock(conn, f"publication/target/{row['target']}")
            pending = conn.execute("""
                SELECT 1 FROM hh_publications WHERE target=%s AND status IN ('sending','unknown')
                """, (row["target"],)).fetchone()
            if pending:
                raise publication_busy()
            return conn.execute("""
                UPDATE hh_publications SET status='sending', updated_at=clock_timestamp() WHERE plan_id=%s RETURNING *
                """, (plan_id,)).fetchone()

    def finish(self, plan_id, result):
        with self.db.connection(write=True) as conn:
            row = read_plan(conn, plan_id, lock=True)
            if row["status"] != "sending":
                return view(row)
            return self._outcome(conn, plan_id, result)

    def reconcile(self, plan_id, applied, observations):
        with self.db.connection(write=True) as conn:
            row = view(read_plan(conn, plan_id, lock=True))
            if row["status"] != "unknown":
                raise ApplicationError("HH_REVIEW_UNAVAILABLE", "Исход отправки уже изменился.", 409)
            return self._outcome(conn, plan_id, {
                **row["result"], "status": "succeeded" if applied else "failed",
                "code": "HH_READBACK_MATCH" if applied else "HH_READBACK_DIFFERS",
                "previous_code": row["result"].get("code"), "review": observations,
            })

    @staticmethod
    def _outcome(conn, plan_id, result):
        return conn.execute("""
            UPDATE hh_publications SET status=%s, result=%s, updated_at=clock_timestamp()
            WHERE plan_id=%s RETURNING *
            """, (result["status"], Jsonb(result), plan_id)).fetchone()

    @staticmethod
    def _lock(conn, key):
        conn.execute("SELECT pg_advisory_xact_lock(hashtextextended(%s,0))", (key,))
