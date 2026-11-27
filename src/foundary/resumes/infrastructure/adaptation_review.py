"""Хранение и чтение проверок управляемой адаптации."""

from psycopg.types.json import Jsonb

from foundary.common import ApplicationError, checksum, new_id
from foundary.resumes.domain.adaptation_plan import OPERATION_KIND
from foundary.resumes.domain.adaptation_result import adaptation_result, restore_semantic_warnings


def insert_report(conn, operation_id, snapshot, stage, result_id, payload, actor):
    plan = stage["input"]["plan"]
    body = adaptation_result(snapshot["body"], plan, payload)
    conn.execute("INSERT INTO adaptation_reviews(result_id,operation_id,body) VALUES (%s,%s,%s)",
                 (result_id, operation_id, Jsonb(body)))
    conn.execute("""
        INSERT INTO run_artifacts(artifact_id,snapshot_id,kind,body,checksum,actor,reason)
        VALUES (%s,%s,'report',%s,%s,%s,'Проверка адаптированного резюме')
        """, (new_id(), snapshot["snapshot_id"], Jsonb({**body, "attempt_id": str(result_id)}),
              checksum({**body, "attempt_id": str(result_id)}), actor))


def read_report(conn, operation_id, result_id=None):
    row = conn.execute("""
        SELECT r.result_id,r.body,r.created_at,h.body AS human FROM adaptation_reviews r
        LEFT JOIN adaptation_human_reviews h USING (result_id)
        WHERE r.operation_id=%s AND (%s::uuid IS NULL OR r.result_id=%s)
        ORDER BY r.created_at DESC LIMIT 1
        """, (operation_id, result_id, result_id)).fetchone()
    if row and any(item["status"] == "not_run" for item in row["body"]["semantic"]):
        # Восстанавливаем оценку из исходного ответа, сохраняя записанный отчёт.
        context = conn.execute("""
            SELECT s.body AS snapshot, r.body#>'{payload,findings}' AS findings
            FROM run_operations o JOIN run_snapshots s USING (snapshot_id)
            JOIN run_results r ON r.result_id=%s WHERE o.operation_id=%s
            AND r.body#>'{payload,findings}' @> '[{"status":"warning"}]'::jsonb
            """, (row["result_id"], operation_id)).fetchone()
        if context:
            row["body"] = restore_semantic_warnings(context["snapshot"], row["body"], context["findings"])
    return row


def require_adaptation_review(conn, op, snapshot, result):
    row = read_report(conn, op["operation_id"], result["result_id"])
    if not row or row["body"]["status"] == "fail" or (row["human"] and row["human"]["status"] == "fail"):
        raise ApplicationError("ADAPTATION_REVIEW_BLOCKED", "Результат содержит блокирующие замечания.", 409)
    if row["body"]["human_rules"] and not row["human"]:
        raise ApplicationError("ADAPTATION_REVIEW_REQUIRED", "Сохраните ручную проверку результата перед принятием.", 409)


class PostgresAdaptationReviews:
    def __init__(self, db):
        self.db = db

    def read(self, operation_id):
        with self.db.connection() as conn:
            return read_report(conn, operation_id)

    def confirm(self, operation_id, result_id, expected_revision, status, reason):
        with self.db.connection(write=True) as conn:
            op = conn.execute("""
                SELECT o.operation_type,o.status,o.revision,o.snapshot_id,s.result_id FROM run_operations o
                JOIN run_stages s USING(operation_id)
                WHERE o.operation_id=%s AND s.status='waiting_decision' FOR UPDATE OF o
                """, (operation_id,)).fetchone()
            if (not op or op["operation_type"] != OPERATION_KIND or op["status"] != "waiting_decision"
                    or op["revision"] != expected_revision or str(op["result_id"]) != result_id):
                raise ApplicationError("REVISION_CONFLICT", "Редакция проверки изменилась. Откройте текущий результат.", 409)
            report = conn.execute("SELECT body FROM adaptation_reviews WHERE result_id=%s", (result_id,)).fetchone()["body"]
            body = {"actor": "local_operator", "status": status, "reason": reason, "rules": list(report["human_rules"]),
                    "document_hash": report["document_hash"]}
            inserted = conn.execute("""
                INSERT INTO adaptation_human_reviews(result_id,body) VALUES (%s,%s)
                ON CONFLICT DO NOTHING RETURNING result_id
                """, (result_id, Jsonb(body))).fetchone()
            if inserted is None:
                saved = conn.execute("SELECT body FROM adaptation_human_reviews WHERE result_id=%s", (result_id,)).fetchone()["body"]
                if saved != body:
                    raise ApplicationError("REVISION_CONFLICT", "Решение по этой попытке уже записано.", 409)
            else:
                artifact = {**body, "method": "human", "attempt_id": result_id}
                conn.execute("""
                    INSERT INTO run_artifacts(artifact_id,snapshot_id,kind,body,checksum,actor,reason)
                    VALUES (%s,%s,'report',%s,%s,'local_operator','Ручная проверка адаптированного резюме')
                    """, (new_id(), op["snapshot_id"], Jsonb(artifact), checksum(artifact)))
            return body
