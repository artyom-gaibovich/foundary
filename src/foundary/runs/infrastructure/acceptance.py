"""Сохранённый журнал доставки решения о принятии."""

from foundary.common import canonical
from foundary.runs.domain.acceptance import ResumeResultAccepted


class PostgresAcceptanceOutbox:
    def __init__(self, db):
        self.db = db

    def pending(self, limit):
        with self.db.connection() as conn:
            rows = conn.execute("""
                SELECT operation_id,decision_id,request_hash,payload FROM run_acceptance_events
                WHERE delivered_at IS NULL AND NOT permanent_failure AND available_at<=clock_timestamp()
                ORDER BY available_at,decision_id LIMIT %s
                """, (limit,)).fetchall()
        return tuple(ResumeResultAccepted(str(row["operation_id"]), str(row["decision_id"]),
                                          row["request_hash"], canonical(row["payload"])) for row in rows)

    def delivered(self, event, version_id):
        with self.db.connection(write=True) as conn:
            conn.execute("""
                UPDATE run_acceptance_events SET delivered_at=clock_timestamp(),version_id=%s,
                    deliveries=deliveries+1,error_code=NULL,permanent_failure=false
                WHERE decision_id=%s AND operation_id=%s AND request_hash=%s AND delivered_at IS NULL
                """, (version_id, event.decision_id, event.operation_id, event.request_hash))

    def failed(self, event, *, permanent):
        code = "ACCEPTANCE_REJECTED" if permanent else "ACCEPTANCE_UNAVAILABLE"
        with self.db.connection(write=True) as conn:
            conn.execute("""
                UPDATE run_acceptance_events SET deliveries=deliveries+1,error_code=%s,permanent_failure=%s,
                    available_at=clock_timestamp() + LEAST(300, 2 ^ LEAST(deliveries+1,9)) * interval '1 second'
                WHERE decision_id=%s AND operation_id=%s AND request_hash=%s AND delivered_at IS NULL AND NOT permanent_failure
                """, (code, permanent, event.decision_id, event.operation_id, event.request_hash))
