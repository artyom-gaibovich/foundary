"""Транзакционная граница операции и захват готового этапа PostgreSQL."""

import json
from psycopg.types.json import Jsonb

from foundary.common import ApplicationError, Audit, canonical, checksum, new_id
from foundary.employer.domain.follow_up import OPERATION as EMPLOYER_OPERATION, REJECTION, check_rejection_quotes
from foundary.resumes.domain.adaptation_plan import OPERATION_KIND as ADAPTATION_OPERATION
from foundary.resumes.domain.intake import IMPORT_OPERATIONS
from foundary.runs.domain.model_result import validate_payload
from foundary.runs.infrastructure.execution_logging import execution_transaction, operation_event
from foundary.runtime_logging import current_correlation_id
from foundary.runs.domain.execution import (
    AttemptAuthority, ERROR_MESSAGES, LEASE, STAGE_TIMEOUT, StageLease,
    assert_request_hash, assert_result_hash, cancelled_error, check_transition,
    retry_at, stale_attempt, state_conflict, validate_result, validate_resume_proposal,
)
from foundary.settings.domain.design_proposal import OPERATION_KIND

SYSTEM = "execution"
UNFINISHED = "status NOT IN ('succeeded','cancelled')"
TABLES = {"operation": ("run_operations", "operation_id"), "stage": ("run_stages", "stage_id"),
          "attempt": ("run_attempts", "attempt_id")}


def transition(conn, scope, row, status, audit, operation_id, stage_id=None, attempt_id=None):
    before = row.get("status")
    check_transition(scope, before, status)
    table, key = TABLES[scope]
    if before is not None:
        revision = ", revision=revision+1, updated_at=clock_timestamp()" if scope == "operation" else ""
        conn.execute(f"UPDATE {table} SET status=%s{revision} WHERE {key}=%s", (status, row[key]))
    conn.execute("""
        INSERT INTO run_transitions(operation_id,stage_id,attempt_id,scope,from_status,to_status,actor,reason)
        VALUES (%s,%s,%s,%s,%s,%s,%s,%s)
        """, (operation_id, stage_id, attempt_id, scope, before, status, audit.actor, audit.reason))
    row["status"] = status


def operation(conn, operation_id):
    row = conn.execute("SELECT * FROM run_operations WHERE operation_id=%s FOR UPDATE", (operation_id,)).fetchone()
    if row is None:
        raise ApplicationError("OPERATION_NOT_FOUND", "Операция не найдена.", 404)
    return row


def current_stage(conn, operation_id):
    return conn.execute(f"""
        SELECT * FROM run_stages WHERE operation_id=%s AND {UNFINISHED} ORDER BY position LIMIT 1
        """, (operation_id,)).fetchone()


def database_time(conn):
    return conn.execute("SELECT clock_timestamp() AS now").fetchone()["now"]


def set_ready(conn, op, stage, audit, *, from_request=False):
    conn.execute("""
        UPDATE run_stages SET available_at=clock_timestamp(),deadline_at=NULL,automatic_attempts=0,error_code=NULL
        WHERE stage_id=%s
        """, (stage["stage_id"],))
    transition(conn, "stage", stage, "ready", audit, op["operation_id"], stage["stage_id"])
    transition(conn, "operation", op, "queued", audit, op["operation_id"])
    operation_event("operation.queued", "INFO", "queued", op, stage, from_request=from_request)


def activate(conn, op, stage, audit, *, from_request=False):
    if stage["approval_required"]:
        transition(conn, "stage", stage, "waiting_decision", audit, op["operation_id"], stage["stage_id"])
        if op["status"] != "waiting_decision":
            transition(conn, "operation", op, "waiting_decision", audit, op["operation_id"])
        else:
            conn.execute("UPDATE run_operations SET revision=revision+1,updated_at=clock_timestamp() WHERE operation_id=%s",
                         (op["operation_id"],))
        operation_event("operation.waiting_decision", "INFO", "waiting_decision", op, stage, from_request=from_request)
    else:
        set_ready(conn, op, stage, audit, from_request=from_request)


def cancel_remaining(conn, op, audit, *, attempt=None, now=None, from_request=False):
    stages = conn.execute(f"SELECT * FROM run_stages WHERE operation_id=%s AND {UNFINISHED} ORDER BY position",
                          (op["operation_id"],)).fetchall()
    for stage in stages:
        transition(conn, "stage", stage, "cancelled", audit, op["operation_id"], stage["stage_id"])
    transition(conn, "operation", op, "cancelled", audit, op["operation_id"])
    operation_event("operation.completed", "INFO", "cancelled", op, stages[0] if stages else None,
                    attempt, now=now, from_request=from_request)


def snapshot(conn, snapshot_id):
    row = conn.execute("SELECT * FROM run_snapshots WHERE snapshot_id=%s", (snapshot_id,)).fetchone()
    if row is None:
        raise ApplicationError("SNAPSHOT_NOT_FOUND", "Контекст запуска не найден.", 404)
    return row


def verify_operation_snapshot(value, context):
    if (str(context["operation_id"]) != value.operation_id or context["checksum"] != value.snapshot_hash
            or context["body"].get("operation_kind") != value.operation_type):
        raise ApplicationError("PLAN_STALE", "Снимок и тип операции не совпадают с подготовленным входом.", 409)


class PostgresOperationPreparationReader:
    def __init__(self, db, source_admission=None):
        self.db = db
        self.source_admission = source_admission

    def pending_executor(self, value):
        with self.db.connection() as conn:
            context = snapshot(conn, value.snapshot_id)
            verify_operation_snapshot(value, context)
            existing = conn.execute("""
                SELECT input_hash FROM run_operations WHERE operation_type=%s AND request_id=%s
                """, (value.operation_type, value.request_id)).fetchone()
            if existing:
                assert_request_hash(existing["input_hash"], value.input_hash)
                return None
            if self.source_admission:
                self.source_admission(conn, value.operation_type, context["body"])
        return context["body"]["executor"] if context["managed_executor"] else None


class PostgresOperationCommands:
    def __init__(self, db, *, accept_design=None, source_admission=None, check_adaptation=None):
        self.db = db
        self.accept_design = accept_design
        self.source_admission = source_admission
        self.check_adaptation = check_adaptation

    def prepare(self, value):
        correlation_id = current_correlation_id()
        with execution_transaction(self.db) as conn:
            context = snapshot(conn, value.snapshot_id)
            verify_operation_snapshot(value, context)
            if self.source_admission:
                self.source_admission(conn, value.operation_type, context["body"])
            created = conn.execute("""
                INSERT INTO run_operations(operation_id,snapshot_id,operation_type,request_id,input_hash,status,actor,reason,correlation_id)
                VALUES (%s,%s,%s,%s,%s,'preparing',%s,%s,%s)
                ON CONFLICT DO NOTHING RETURNING operation_id
                """, (value.operation_id, value.snapshot_id, value.operation_type, value.request_id,
                      value.input_hash, value.audit.actor, value.audit.reason, correlation_id)).fetchone()
            if created is None:
                existing = conn.execute("""
                    SELECT operation_id,input_hash FROM run_operations WHERE operation_type=%s AND request_id=%s
                    """, (value.operation_type, value.request_id)).fetchone()
                if existing is None:
                    state_conflict()
                assert_request_hash(existing["input_hash"], value.input_hash)
                return str(existing["operation_id"])

            op = {"operation_id": value.operation_id, "snapshot_id": value.snapshot_id, "correlation_id": correlation_id}
            transition(conn, "operation", op, "preparing", value.audit, value.operation_id)
            for index, item in enumerate(value.stages):
                stage = item.definition
                conn.execute("""
                    INSERT INTO run_stages(stage_id,operation_id,position,kind,title,input,input_hash,status,review,approval_required)
                    VALUES (%s,%s,%s,%s,%s,%s,%s,'pending',%s,%s)
                    """, (item.stage_id, value.operation_id, index, stage.kind, stage.title, Jsonb(json.loads(stage.input_json)),
                          item.input_hash, stage.review, stage.approval_required))
                transition(conn, "stage", {}, "pending", value.audit, value.operation_id, item.stage_id)
            activate(conn, op, current_stage(conn, value.operation_id), value.audit)
            return value.operation_id

    def cancel(self, operation_id, audit):
        with execution_transaction(self.db) as conn:
            op = operation(conn, operation_id)
            if op["status"] in {"cancel_requested", "cancelled"}:
                return
            if op["status"] == "running":
                transition(conn, "operation", op, "cancel_requested", audit, operation_id)
                operation_event("operation.cancel.requested", "INFO", "cancel_requested", op,
                                current_stage(conn, operation_id), from_request=True)
            else:
                cancel_remaining(conn, op, audit, from_request=True)

    def retry(self, operation_id, audit):
        with execution_transaction(self.db) as conn:
            op = operation(conn, operation_id)
            if op["status"] != "failed":
                state_conflict()
            stage = current_stage(conn, operation_id)
            if stage["error_code"] == "EXTERNAL_OUTCOME_UNKNOWN":
                state_conflict()
            set_ready(conn, op, stage, audit, from_request=True)

    def decide(self, operation_id, decision):
        body = decision.body()
        request_hash = checksum(body)
        with execution_transaction(self.db) as conn:
            op = operation(conn, operation_id)
            existing = conn.execute("SELECT operation_id,request_hash FROM run_decisions WHERE decision_id=%s",
                                    (decision.decision_id,)).fetchone()
            if existing is not None:
                if str(existing["operation_id"]) != operation_id:
                    state_conflict()
                assert_request_hash(existing["request_hash"], request_hash)
                return
            if op["status"] in {"cancel_requested", "cancelled"}:
                cancelled_error()
            if op["status"] != "waiting_decision":
                state_conflict()
            context = snapshot(conn, op["snapshot_id"])
            stage = current_stage(conn, operation_id)
            result = conn.execute("SELECT * FROM run_results WHERE result_id=%s", (stage["result_id"],)).fetchone()
            target = result["checksum"] if result else stage["input_hash"]
            if (str(stage["stage_id"]) != decision.stage_id or op["revision"] != decision.expected_revision
                    or context["checksum"] != decision.snapshot_hash or target != decision.target_hash):
                raise ApplicationError("PLAN_STALE", "Основание решения изменилось. Перечитайте операцию.", 409)
            expected = "accept" if result and stage["review"] in {"resume", "report"} else "approve"
            if decision.action not in {expected, "reject"}:
                raise ApplicationError("DECISION_INVALID", "Решение не соответствует ожидаемому действию.")
            if op["operation_type"] == ADAPTATION_OPERATION:
                if self.check_adaptation is None:
                    state_conflict()
                self.check_adaptation(conn, op, stage, context, result, decision)
            inserted = conn.execute("""
                INSERT INTO run_decisions(decision_id,operation_id,stage_id,request_hash,body)
                VALUES (%s,%s,%s,%s,%s) ON CONFLICT DO NOTHING RETURNING decision_id
                """, (decision.decision_id, operation_id, stage["stage_id"], request_hash, Jsonb(body))).fetchone()
            if inserted is None:
                state_conflict()
            conn.execute("UPDATE run_stages SET decision_id=%s WHERE stage_id=%s", (decision.decision_id, stage["stage_id"]))
            if decision.action == "reject":
                cancel_remaining(conn, op, decision.audit, from_request=True)
            elif not result:
                set_ready(conn, op, stage, decision.audit, from_request=True)
            else:
                if op["operation_type"] == OPERATION_KIND:
                    if self.accept_design is None:
                        state_conflict()
                    self.accept_design(conn, operation_id, decision)
                if stage["review"] == "resume":
                    self._accepted_resume(conn, op, context, result, decision)
                transition(conn, "stage", stage, "succeeded", decision.audit, operation_id, stage["stage_id"])
                if decision.action == "accept":
                    transition(conn, "operation", op, "succeeded", decision.audit, operation_id)
                    operation_event("operation.completed", "INFO", "succeeded", op, stage, from_request=True)
                else:
                    activate(conn, op, current_stage(conn, operation_id), decision.audit, from_request=True)

    @staticmethod
    def _accepted_resume(conn, op, context, result, decision):
        document = result["body"]["payload"].get("document")
        if not isinstance(document, dict):
            raise ApplicationError("EXECUTOR_RESPONSE_INVALID", "В сохранённом результате нет документа резюме.")
        source = context["body"]["source_document"]
        parent_id = source.get("version_id") if isinstance(source, dict) else None
        workspace = context["body"].get("adaptation", {}).get("workspace")
        if workspace:
            parent_id = workspace["input_version_id"]
        definition = context["body"]["definition"]
        if not isinstance(definition, dict) or document.get("structure_revision_id") != definition.get("revision_id"):
            raise ApplicationError("PLAN_STALE", "Структура результата не совпадает со снимком.", 409)
        payload = {"document": {**document, "version_id": new_id()}, "parent_version_id": parent_id,
                   "actor": decision.audit.actor, "reason": decision.audit.reason}
        conn.execute("""
            INSERT INTO run_acceptance_events(decision_id,operation_id,request_hash,payload)
            VALUES (%s,%s,%s,%s)
            """, (decision.decision_id, op["operation_id"], checksum(payload), Jsonb(payload)))


class PostgresStageQueue:
    def __init__(self, db, *, lease=LEASE, stage_timeout=STAGE_TIMEOUT, adapter_type=None,
                 store_design_result=None, store_resume_result=None, store_adaptation_result=None):
        self.db = db
        self.adapter_type = adapter_type
        self.store_design_result = store_design_result
        self.store_resume_result = store_resume_result
        self.store_adaptation_result = store_adaptation_result
        self.lease = lease
        self.stage_timeout = stage_timeout

    def claim(self, worker_id, supported_kinds, models=None, *, operation_id=None):
        if not worker_id.strip() or len(worker_id) > 180:
            raise ApplicationError("OPERATION_INPUT_INVALID", "Укажите идентификатор исполнителя.")
        with execution_transaction(self.db) as conn:
            op = conn.execute("""
                SELECT o.* FROM run_operations o JOIN run_snapshots c USING (snapshot_id)
                JOIN run_stages s ON s.operation_id=o.operation_id AND s.status='ready'
                WHERE o.status='queued' AND s.available_at<=clock_timestamp() AND s.kind=ANY(%s)
                    AND CASE WHEN %s::text IS NULL THEN NOT c.managed_executor
                        ELSE c.managed_executor AND c.body#>>'{executor,adapter_type}'=%s END
                    AND (%s::text[] IS NULL OR c.body#>>'{executor,model}'=ANY(%s::text[]))
                    AND (%s::uuid IS NULL OR o.operation_id=%s::uuid)
                ORDER BY s.available_at,o.created_at,o.operation_id LIMIT 1 FOR UPDATE OF o SKIP LOCKED
                """, (list(supported_kinds), self.adapter_type, self.adapter_type, models, models,
                      operation_id, operation_id)).fetchone()
            if op is None:
                return None
            now = database_time(conn)
            stage = current_stage(conn, op["operation_id"])
            deadline = stage["deadline_at"] or now + self.stage_timeout
            if now >= deadline:
                audit = Audit(SYSTEM, ERROR_MESSAGES["STAGE_DEADLINE"])
                self._set_failed(conn, op, stage, audit, "STAGE_DEADLINE")
                return None

            context = snapshot(conn, op["snapshot_id"])
            operation_id, stage_id = str(op["operation_id"]), str(stage["stage_id"])
            results = conn.execute("""
                SELECT s.stage_id,s.kind,s.input_hash,r.body,r.checksum FROM run_stages s
                JOIN run_results r USING (result_id) WHERE s.operation_id=%s AND s.position<%s ORDER BY s.position
                """, (operation_id, stage["position"])).fetchall()
            for item in results:
                item["stage_id"] = str(item["stage_id"])
            decisions = [row["body"] for row in conn.execute("""
                SELECT body FROM run_decisions WHERE operation_id=%s ORDER BY created_at,decision_id
                """, (operation_id,)).fetchall()]
            input_hash = checksum({"stage_input_hash": stage["input_hash"], "dependencies": results, "decisions": decisions})
            expires_at = min(now + self.lease, deadline)
            number = stage["fencing_counter"] + 1
            attempt_id, token = new_id(), new_id()
            conn.execute("""
                INSERT INTO run_attempts(attempt_id,stage_id,number,worker_id,lease_token,fencing_counter,status,
                  leased_at,expires_at,input_hash) VALUES (%s,%s,%s,%s,%s,%s,'leased',%s,%s,%s)
                """, (attempt_id, stage_id, number, worker_id, token, number, now, expires_at, input_hash))
            conn.execute("""
                UPDATE run_stages SET fencing_counter=%s,automatic_attempts=automatic_attempts+1,deadline_at=%s,error_code=NULL
                WHERE stage_id=%s
                """, (number, deadline, stage_id))
            audit = Audit(worker_id, "Захват этапа")
            transition(conn, "attempt", {}, "leased", audit, operation_id, stage_id, attempt_id)
            transition(conn, "stage", stage, "leased", audit, operation_id, stage_id)
            transition(conn, "operation", op, "running", audit, operation_id)

            authority = AttemptAuthority(operation_id, stage_id, attempt_id, worker_id, token, number)
            return StageLease(authority, stage["kind"], input_hash, canonical(stage["input"]),
                              canonical(context["body"]), str(context["snapshot_id"]), context["checksum"],
                              canonical(results), canonical(decisions), (expires_at - now).total_seconds(),
                              (deadline - now).total_seconds(), str(op["correlation_id"] or operation_id))

    def _authority(self, conn, authority):
        op = operation(conn, authority.operation_id)
        context = snapshot(conn, op["snapshot_id"])
        adapter = context["body"]["executor"]["adapter_type"] if context["managed_executor"] else None
        if adapter != self.adapter_type:
            stale_attempt()
        stage = conn.execute("SELECT * FROM run_stages WHERE stage_id=%s AND operation_id=%s",
                             (authority.stage_id, authority.operation_id)).fetchone()
        attempt = conn.execute("""
            SELECT * FROM run_attempts WHERE attempt_id=%s AND stage_id=%s AND worker_id=%s
              AND lease_token=%s AND fencing_counter=%s
            """, (authority.attempt_id, authority.stage_id, authority.worker_id, authority.lease_token,
                  authority.fencing_counter)).fetchone()
        if not attempt or not stage or stage["fencing_counter"] != attempt["fencing_counter"]:
            stale_attempt()
        return op, stage, attempt, database_time(conn)

    @staticmethod
    def _live(op, stage, attempt, now, *, allow_cancel=False):
        if not allow_cancel and op["status"] in {"cancel_requested", "cancelled"}:
            cancelled_error()
        if (op["status"] not in {"running", "cancel_requested"} or stage["status"] != "leased"
                or attempt["status"] not in {"leased", "running"} or now >= attempt["expires_at"]):
            stale_attempt()

    def start(self, authority):
        with execution_transaction(self.db) as conn:
            op, stage, attempt, now = self._authority(conn, authority)
            self._live(op, stage, attempt, now)
            if attempt["status"] == "leased":
                transition(conn, "attempt", attempt, "running", Audit(authority.worker_id, "Начало выполнения"),
                           authority.operation_id, authority.stage_id, authority.attempt_id)
                conn.execute("UPDATE run_attempts SET started_at=%s WHERE attempt_id=%s", (now, authority.attempt_id))
                operation_event("operation.attempt.started", "INFO", "started", op, stage, attempt)

    def heartbeat(self, authority):
        with self.db.connection(write=True) as conn:
            op, stage, attempt, now = self._authority(conn, authority)
            self._live(op, stage, attempt, now, allow_cancel=True)
            if op["status"] == "cancel_requested":
                return True
            conn.execute("UPDATE run_attempts SET heartbeat_at=%s, expires_at=%s WHERE attempt_id=%s",
                         (now, min(now + self.lease, stage["deadline_at"]), authority.attempt_id))
            return False

    def complete(self, authority, result_json):
        with execution_transaction(self.db) as conn:
            op, stage, attempt, now = self._authority(conn, authority)
            if op["status"] in {"cancel_requested", "cancelled"}:
                cancelled_error()
            if attempt["status"] != "succeeded":
                self._live(op, stage, attempt, now)
                if attempt["status"] != "running":
                    stale_attempt()
            result = validate_result(stage["kind"], result_json)
            interview = op["operation_type"] == OPERATION_KIND
            resume_import = op["operation_type"] in IMPORT_OPERATIONS
            adaptation = op["operation_type"] == ADAPTATION_OPERATION
            employer = op["operation_type"] == EMPLOYER_OPERATION
            if self.adapter_type or interview or resume_import or adaptation or employer:
                validate_payload(stage["kind"], result["payload"], interview=interview, employer=employer)
            if employer and stage["kind"] == REJECTION:
                check_rejection_quotes(result["payload"], stage["input"]["message"])
            output = checksum(result)
            if attempt["status"] == "succeeded":
                assert_result_hash(attempt["output_checksum"], output)
                return authority.attempt_id
            if stage["review"] == "resume" and not adaptation:
                validate_resume_proposal(result, snapshot(conn, op["snapshot_id"])["body"])
            # Проверяем срок ещё раз после нормализации ответа в той же блокировке операции.
            self._live(op, stage, attempt, database_time(conn))
            audit = Audit(authority.worker_id, "Сохранён проверенный ответ")
            conn.execute("INSERT INTO run_results(result_id,body,checksum) VALUES (%s,%s,%s)",
                         (authority.attempt_id, Jsonb(result), output))
            if interview:
                if self.store_design_result is None:
                    state_conflict()
                self.store_design_result(conn, authority.operation_id, stage["input"], authority.attempt_id, result["payload"])
            if resume_import:
                if self.store_resume_result is None:
                    state_conflict()
                context = snapshot(conn, op["snapshot_id"])["body"]
                self.store_resume_result(conn, authority.operation_id, authority.attempt_id, context, result["payload"])
            if adaptation:
                if self.store_adaptation_result is None:
                    state_conflict()
                self.store_adaptation_result(conn, authority.operation_id, snapshot(conn, op["snapshot_id"]),
                                             stage, authority.attempt_id, result["payload"], authority.worker_id)
                self._live(op, stage, attempt, database_time(conn))
            conn.execute("UPDATE run_attempts SET finished_at=%s,output_checksum=%s WHERE attempt_id=%s",
                         (now, output, authority.attempt_id))
            conn.execute("UPDATE run_stages SET result_id=%s WHERE stage_id=%s",
                         (authority.attempt_id, authority.stage_id))
            transition(conn, "attempt", attempt, "succeeded", audit, authority.operation_id, authority.stage_id, authority.attempt_id)
            operation_event("operation.attempt.completed", "INFO", "succeeded", op, stage, attempt, now=now)
            if stage["review"] == "none":
                transition(conn, "stage", stage, "succeeded", audit, authority.operation_id, authority.stage_id)
                activate(conn, op, current_stage(conn, authority.operation_id), audit)
            else:
                transition(conn, "stage", stage, "waiting_decision", audit, authority.operation_id, authority.stage_id)
                transition(conn, "operation", op, "waiting_decision", audit, authority.operation_id)
                operation_event("operation.waiting_decision", "INFO", "waiting_decision", op, stage, attempt)
            return authority.attempt_id

    def fail(self, authority, error_code):
        if error_code not in ERROR_MESSAGES:
            raise ApplicationError("OPERATION_INPUT_INVALID", "Код ошибки исполнителя неизвестен.")
        with execution_transaction(self.db) as conn:
            op, stage, attempt, now = self._authority(conn, authority)
            self._live(op, stage, attempt, now)
            if attempt["status"] != "running":
                stale_attempt()
            self._close_failed(conn, op, stage, attempt, now, "failed", error_code)

    def acknowledge_cancel(self, authority):
        with execution_transaction(self.db) as conn:
            op, stage, attempt, now = self._authority(conn, authority)
            if op["status"] == "cancelled" and attempt["status"] == "cancelled":
                return
            self._live(op, stage, attempt, now, allow_cancel=True)
            if op["status"] != "cancel_requested":
                state_conflict()
            self._close_cancelled(conn, op, stage, attempt, now, Audit(authority.worker_id, "Остановка подтверждена"))

    def recover_expired(self):
        recovered = 0
        # За одну транзакцию меняется состояние одной операции.
        for _ in range(50):
            with execution_transaction(self.db) as conn:
                op = conn.execute("""
                    SELECT o.* FROM run_operations o
                    JOIN run_stages s ON s.operation_id=o.operation_id AND s.status IN ('leased','ready')
                    LEFT JOIN run_attempts a ON a.stage_id=s.stage_id AND a.status IN ('leased','running')
                    WHERE (a.expires_at<=clock_timestamp() AND o.status IN ('running','cancel_requested'))
                       OR (s.deadline_at<=clock_timestamp() AND s.status='ready' AND o.status='queued')
                    ORDER BY COALESCE(a.expires_at,s.deadline_at) LIMIT 1 FOR UPDATE OF o SKIP LOCKED
                    """).fetchone()
                if op is None:
                    break
                stage = current_stage(conn, op["operation_id"])
                if op["status"] == "queued":
                    if stage["deadline_at"] is None or stage["deadline_at"] > database_time(conn):
                        continue
                    audit = Audit(SYSTEM, ERROR_MESSAGES["STAGE_DEADLINE"])
                    self._set_failed(conn, op, stage, audit, "STAGE_DEADLINE")
                    recovered += 1
                    continue
                attempt = conn.execute("""
                    SELECT * FROM run_attempts WHERE stage_id=%s AND status IN ('leased','running')
                    """, (stage["stage_id"],)).fetchone()
                now = database_time(conn)
                if attempt["expires_at"] > now:
                    continue
                if op["status"] == "cancel_requested":
                    self._close_cancelled(conn, op, stage, attempt, now, Audit(SYSTEM, "Аренда отменённой попытки истекла"))
                else:
                    code = "STAGE_DEADLINE" if now >= stage["deadline_at"] else "LEASE_EXPIRED"
                    self._close_failed(conn, op, stage, attempt, now, "expired", code)
                recovered += 1
        return recovered

    @staticmethod
    def _close_cancelled(conn, op, stage, attempt, now, audit):
        conn.execute("UPDATE run_attempts SET finished_at=%s WHERE attempt_id=%s", (now, attempt["attempt_id"]))
        transition(conn, "attempt", attempt, "cancelled", audit, op["operation_id"], stage["stage_id"], attempt["attempt_id"])
        operation_event("operation.attempt.completed", "INFO", "cancelled", op, stage, attempt, now=now)
        cancel_remaining(conn, op, audit, attempt=attempt, now=now)

    @staticmethod
    def _set_failed(conn, op, stage, audit, error_code, attempt=None):
        conn.execute("UPDATE run_stages SET error_code=%s,available_at=NULL WHERE stage_id=%s",
                     (error_code, stage["stage_id"]))
        transition(conn, "stage", stage, "failed", audit, op["operation_id"], stage["stage_id"])
        transition(conn, "operation", op, "failed", audit, op["operation_id"])
        operation_event("operation.completed", "ERROR", "failed", op, stage, attempt, error_code=error_code)

    def _close_failed(self, conn, op, stage, attempt, now, status, error_code):
        audit = Audit(SYSTEM, ERROR_MESSAGES[error_code])
        conn.execute("UPDATE run_attempts SET finished_at=%s,error_code=%s WHERE attempt_id=%s",
                     (now, error_code, attempt["attempt_id"]))
        transition(conn, "attempt", attempt, status, audit, op["operation_id"], stage["stage_id"], attempt["attempt_id"])
        operation_event("operation.attempt.completed", "WARNING", status, op, stage, attempt, error_code=error_code,
                        now=now)
        available_at = retry_at(now, stage["deadline_at"], stage["automatic_attempts"], error_code)
        if available_at is None:
            self._set_failed(conn, op, stage, audit, error_code, attempt)
        else:
            conn.execute("UPDATE run_stages SET available_at=%s,error_code=%s WHERE stage_id=%s",
                         (available_at, error_code, stage["stage_id"]))
            transition(conn, "stage", stage, "ready", audit, op["operation_id"], stage["stage_id"])
            transition(conn, "operation", op, "queued", audit, op["operation_id"])
            operation_event("operation.retry.scheduled", "WARNING", "scheduled", op, stage, attempt, error_code=error_code)
