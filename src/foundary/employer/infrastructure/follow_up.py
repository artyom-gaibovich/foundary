"""Хранение связей операций и редакций письма в PostgreSQL."""

from foundary.common import ApplicationError, Audit, new_id
from foundary.employer.domain.follow_up import COVER
from foundary.runs.domain.execution import Decision, assert_request_hash, state_conflict


class PostgresFollowUpReader:
    def __init__(self, db):
        self.db = db

    def request(self, operation_id):
        with self.db.connection() as conn:
            return self.request_in_transaction(conn, operation_id)

    @staticmethod
    def request_in_transaction(conn, operation_id):
        return conn.execute("SELECT request_hash FROM employer_follow_ups WHERE operation_id=%s",
                            (operation_id,)).fetchone()

    def history(self, version_id):
        return self._entries(version_id, by_operation=False)

    def entry(self, operation_id):
        rows = self._entries(operation_id, by_operation=True)
        return rows[0] if rows else None

    def _entries(self, identifier, *, by_operation):
        field = "f.operation_id" if by_operation else "f.version_id"
        with self.db.connection() as conn:
            return conn.execute(f"""
                SELECT f.operation_id, f.version_id, f.demand_id, f.vacancy_key, o.status, o.created_at,
                       p.body->'demand'->'vacancy' AS vacancy,
                       p.body->'executor'->>'model' AS model,
                       s.kind, s.input->>'message' AS message, s.error_code, s.result_id,
                       CASE WHEN o.status NOT IN ('cancelled', 'cancel_requested')
                            THEN r.body->'payload' END AS result,
                       l.body AS letter, COALESCE(l.revision, 0) AS letter_revision
                FROM employer_follow_ups f JOIN run_operations o USING (operation_id)
                JOIN run_snapshots p USING (snapshot_id)
                JOIN run_stages s ON s.operation_id=o.operation_id
                LEFT JOIN run_results r USING (result_id)
                LEFT JOIN LATERAL (
                    SELECT body, revision FROM employer_letter_revisions WHERE operation_id=f.operation_id
                    ORDER BY revision DESC LIMIT 1
                ) l ON true
                WHERE {field}=%s ORDER BY o.created_at DESC, f.operation_id
                """, (identifier,)).fetchall()

    def options(self):
        with self.db.connection() as conn:
            return conn.execute("""
                SELECT s.snapshot_id, s.created_at, s.body->>'mode' AS mode,
                       COALESCE(s.body#>>'{selection,name}', NULLIF(s.body#>>'{input,filters,search_query}',''),
                                s.body#>>'{vacancies,0,title}') AS label,
                       (SELECT jsonb_agg(jsonb_build_object('key', vacancy->>'key', 'title', vacancy->>'title'))
                        FROM jsonb_array_elements(s.body->'vacancies') vacancy) AS vacancies
                FROM demand_snapshots s ORDER BY s.created_at DESC, s.snapshot_id LIMIT 100
                """).fetchall()


class PostgresFollowUpWriter:
    def __init__(self, transaction, persist_operation, decide):
        self.transaction, self.persist_operation, self.decide = transaction, persist_operation, decide

    def launch(self, value, digest, context, operation):
        with self.transaction() as conn:
            conn.execute("SELECT pg_advisory_xact_lock(hashtextextended(%s,0))", (f"employer/{value.request_id}",))
            existing = PostgresFollowUpReader.request_in_transaction(conn, value.request_id)
            if existing:
                assert_request_hash(existing["request_hash"], digest)
                return value.request_id
            self.persist_operation(conn, context, operation)
            conn.execute("""
                INSERT INTO employer_follow_ups(operation_id,version_id,demand_id,vacancy_key,request_hash)
                VALUES (%s,%s,%s,%s,%s)
                """, (value.request_id, value.version_id, value.demand_id, value.vacancy_key, digest))
        return value.request_id

    def save_letter(self, value, text):
        with self.transaction() as conn:
            row = conn.execute("""
                SELECT o.status, o.revision, p.checksum AS snapshot_hash, s.stage_id, s.result_id,
                       r.checksum AS result_hash
                FROM employer_follow_ups f JOIN run_operations o USING (operation_id)
                JOIN run_snapshots p USING (snapshot_id) JOIN run_stages s ON s.operation_id=o.operation_id
                LEFT JOIN run_results r USING (result_id)
                WHERE f.operation_id=%s AND s.kind=%s FOR UPDATE OF o
                """, (value.operation_id, COVER)).fetchone()
            if not row:
                raise ApplicationError("LETTER_NOT_FOUND", "Сопроводительное письмо не найдено.", 404)
            if row["status"] not in {"waiting_decision", "succeeded"} or str(row["result_id"]) != value.result_id:
                state_conflict()
            previous = conn.execute("""
                SELECT revision,body FROM employer_letter_revisions WHERE operation_id=%s
                ORDER BY revision DESC LIMIT 1
                """, (value.operation_id,)).fetchone()
            revision = previous["revision"] if previous else 0
            if previous and previous["body"] == text and revision in {value.expected_revision, value.expected_revision + 1}:
                return revision
            if revision != value.expected_revision:
                raise ApplicationError("REVISION_CONFLICT", "Письмо уже изменилось. Откройте сохранённую редакцию.", 409)
            if row["status"] == "waiting_decision":
                self.decide(conn, value.operation_id, Decision(
                    new_id(), str(row["stage_id"]), row["revision"], row["snapshot_hash"], row["result_hash"],
                    "accept", Audit("local_operator", "Письмо просмотрено и сохранено"),
                ))
            conn.execute("""
                INSERT INTO employer_letter_revisions(operation_id,revision,result_id,body) VALUES (%s,%s,%s,%s)
                """, (value.operation_id, revision + 1, value.result_id, text))
        return revision + 1
