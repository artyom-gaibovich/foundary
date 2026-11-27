"""Проекция операций для оператора без секретов аренды и необработанных ответов."""

from foundary.common import ApplicationError
from foundary.runs.domain.execution import ERROR_MESSAGES


def error_fields(row):
    if row and row.get("error_code"):
        row["error_message"] = ERROR_MESSAGES[row["error_code"]]
    return row


class PostgresOperationReader:
    def __init__(self, db):
        self.db = db

    def list(self, limit, offset):
        with self.db.connection() as conn:
            return conn.execute("""
                SELECT o.operation_id,o.operation_type,o.status,o.created_at,o.updated_at,o.reason,
                       s.title AS stage_title,s.error_code
                FROM run_operations o
                LEFT JOIN LATERAL (
                    SELECT title,error_code FROM run_stages WHERE operation_id=o.operation_id
                    ORDER BY (status IN ('succeeded','cancelled')),
                             CASE WHEN status IN ('succeeded','cancelled') THEN -position ELSE position END LIMIT 1
                ) s ON true
                ORDER BY o.created_at DESC,o.operation_id LIMIT %s OFFSET %s
                """, (limit, offset)).fetchall()

    def detail(self, operation_id):
        with self.db.connection() as conn:
            # Несколько проекций одного экрана используют один снимок MVCC.
            conn.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY")
            op = conn.execute("""
                SELECT o.*,snapshot.checksum AS snapshot_hash,
                       snapshot.body#>>'{executor,model}' AS model,
                       CASE WHEN snapshot.managed_executor THEN snapshot.body#>'{executor}' END AS executor,
                       snapshot.body#>>'{source_document,version_id}' AS source_version_id,
                       design.session_id AS design_session_id,
                       CASE WHEN imported.operation_id IS NOT NULL THEN jsonb_build_object(
                           'source_artifact_id',imported.source_artifact_id,
                           'draft_id',coalesce(imported.draft_id,parsed.draft_id),
                           'version_id',accepted.version_id,
                           'structural_status',structure_report.body->>'status'
                       ) END AS resume_import
                FROM run_operations o JOIN run_snapshots snapshot USING (snapshot_id)
                LEFT JOIN profession_design_messages design ON design.operation_id=o.operation_id
                LEFT JOIN resume_import_operations imported ON imported.operation_id=o.operation_id
                LEFT JOIN resume_review_drafts parsed ON parsed.parse_operation_id=o.operation_id
                LEFT JOIN accepted_resume_inputs accepted ON accepted.draft_id=coalesce(imported.draft_id,parsed.draft_id)
                LEFT JOIN resume_input_reports structure_report
                    ON structure_report.draft_id=coalesce(imported.draft_id,parsed.draft_id) AND structure_report.method='deterministic'
                WHERE o.operation_id=%s
                """, (operation_id,)).fetchone()
            if op is None:
                raise ApplicationError("OPERATION_NOT_FOUND", "Операция не найдена.", 404)
            stages = conn.execute("""
                SELECT s.stage_id,s.position,s.kind,s.title,s.input,s.input_hash,s.status,s.review,
                       s.available_at,s.deadline_at,s.fencing_counter AS attempt_number,s.error_code,
                       r.result_id,r.body AS result,r.checksum AS result_checksum
                FROM run_stages s LEFT JOIN run_results r USING (result_id)
                WHERE s.operation_id=%s ORDER BY s.position
                """, (operation_id,)).fetchall()
            attempts = conn.execute("""
                SELECT a.attempt_id,a.stage_id,a.number,a.worker_id,a.fencing_counter,a.status,
                       a.leased_at,a.started_at,a.expires_at,a.heartbeat_at,a.finished_at,a.input_hash,
                       a.output_checksum,a.error_code
                FROM run_attempts a JOIN run_stages s USING (stage_id)
                WHERE s.operation_id=%s ORDER BY s.position,a.number
                """, (operation_id,)).fetchall()
            decisions = conn.execute("""
                SELECT decision_id,stage_id,body,created_at FROM run_decisions WHERE operation_id=%s
                ORDER BY created_at,decision_id
                """, (operation_id,)).fetchall()
            transitions = conn.execute("""
                SELECT transition_id,stage_id,attempt_id,scope,from_status,to_status,actor,reason,occurred_at
                FROM run_transitions WHERE operation_id=%s ORDER BY transition_id
                """, (operation_id,)).fetchall()
            acceptance = conn.execute("""
                SELECT decision_id,version_id,deliveries,available_at,delivered_at,error_code,
                       CASE WHEN delivered_at IS NOT NULL THEN 'delivered'
                            WHEN permanent_failure THEN 'failed'
                            WHEN error_code IS NOT NULL THEN 'retrying'
                            ELSE 'pending' END AS status
                FROM run_acceptance_events WHERE operation_id=%s
                """, (operation_id,)).fetchone()

        current = next((stage for stage in stages if stage["status"] not in {"succeeded", "cancelled"}), None)
        actions = []
        if op["status"] not in {"succeeded", "cancelled", "cancel_requested"}:
            actions.append("cancel")
        if op["status"] == "failed" and current and current["error_code"] != "EXTERNAL_OUTCOME_UNKNOWN":
            actions.append("retry")
        decision_target = None
        if op["status"] == "waiting_decision" and current:
            action = "accept" if current["result_id"] and current["review"] in {"report", "resume"} else "approve"
            actions.append(action)
            decision_target = {"stage_id": current["stage_id"], "target_hash": current["result_checksum"] or current["input_hash"],
                               "expected_revision": op["revision"], "snapshot_hash": op["snapshot_hash"]}
        return {**op, "actions": actions, "decision_target": decision_target, "acceptance": error_fields(acceptance),
                "stages": [error_fields(stage) for stage in stages], "attempts": [error_fields(attempt) for attempt in attempts],
                "decisions": decisions, "transitions": transitions}
