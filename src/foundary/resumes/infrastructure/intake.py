"""Привязка долговечных операций импорта и хранение редакций для review."""

import json

from psycopg.types.json import Jsonb

from foundary.common import ApplicationError, checksum, new_id, require_uuid
from foundary.resumes.application.review import acceptance_gate, reports_hash
from foundary.resumes.domain.input_review import deterministic_review, review_gate, semantic_review
from foundary.resumes.domain.intake import LOCAL_OPERATOR, PARSE_OPERATION, REVIEW_OPERATION, gaps, parse_resume


def load_draft(conn, draft_id):
    require_uuid(draft_id)
    row = conn.execute("""
        SELECT d.*, coalesce(r.body->'structure', r.body) AS definition
        FROM resume_review_drafts d JOIN settings_revisions r ON r.revision_id=d.structure_revision_id
        WHERE d.draft_id=%s
        """, (draft_id,)).fetchone()
    if row is None:
        raise ApplicationError("RESUME_DRAFT_NOT_FOUND", "Черновик исходной версии не найден.", 404)
    return row


def insert_report(conn, draft_id, report_id, report, actor, operation_id=None):
    conn.execute("""
        INSERT INTO resume_input_reports(report_id,draft_id,method,operation_id,body,actor)
        VALUES (%s,%s,%s,%s,%s,%s)
        """, (report_id, draft_id, report["method"], operation_id, Jsonb(report), actor))


def insert_draft(conn, definition, document, artifact_id, rules, questions, missing_pages, *,
                 parse_operation_id=None, previous_draft_id=None, parent_version_id=None):
    conn.execute("""
        INSERT INTO resume_review_drafts(draft_id,source_artifact_id,structure_revision_id,document,
            rules,questions,missing_pages,parse_operation_id,previous_draft_id,parent_version_id)
        VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)
        """, (document["version_id"], artifact_id, document["structure_revision_id"], Jsonb(document),
              Jsonb(rules), Jsonb(list(questions)), list(missing_pages), parse_operation_id, previous_draft_id,
              parent_version_id))
    report = deterministic_review(definition, document, rules, missing_pages)
    insert_report(conn, document["version_id"], new_id(), report, "foundary")


def accepted_input(conn, draft_id):
    return conn.execute("SELECT * FROM accepted_resume_inputs WHERE draft_id=%s", (draft_id,)).fetchone()


def latest_reports(conn, draft_id, accepted):
    if accepted:
        rows = conn.execute("""
            SELECT * FROM resume_input_reports WHERE draft_id=%s AND report_id=ANY(%s::uuid[])
            """, (draft_id, accepted["report_ids"])).fetchall()
    else:
        rows = conn.execute("""
            SELECT DISTINCT ON (r.method) r.* FROM resume_input_reports r
            LEFT JOIN run_operations o ON o.operation_id=r.operation_id
            WHERE r.draft_id=%s AND (o.status IS NULL OR o.status IN ('waiting_decision','succeeded'))
            ORDER BY r.method,r.created_at DESC,r.report_id DESC
            """, (draft_id,)).fetchall()
    return {row["method"]: row for row in rows}


def successor(conn, draft_id):
    return conn.execute("SELECT draft_id FROM resume_review_drafts WHERE previous_draft_id=%s", (draft_id,)).fetchone()


def lock_draft(conn, draft_id):
    conn.execute("SELECT draft_id FROM resume_review_drafts WHERE draft_id=%s FOR UPDATE", (draft_id,))


def require_current(draft_successor):
    if draft_successor:
        raise ApplicationError("REVISION_CONFLICT", "Сохранена более новая редакция. Откройте её перед изменением.", 409,
                               details=({"path": "draft_id", "reason": str(draft_successor["draft_id"])},))


class PostgresResumeIntakeReader:
    def __init__(self, db):
        self.db = db

    def draft(self, draft_id):
        with self.db.connection() as conn:
            draft = load_draft(conn, draft_id)
            next_revision = successor(conn, draft_id)
            accepted = accepted_input(conn, draft_id)
            reports = latest_reports(conn, draft_id, accepted)
            operations = conn.execute("""
                SELECT o.operation_id,o.operation_type,o.status,o.updated_at
                FROM resume_import_operations a JOIN run_operations o USING(operation_id)
                WHERE a.draft_id=%s ORDER BY o.created_at DESC
                """, (draft_id,)).fetchall()
        return {**draft,
                "successor_id": next_revision["draft_id"] if next_revision else None,
                "gaps": gaps(draft["definition"], draft["document"]),
                "reports": reports, "review_hash": reports_hash(draft["document"], reports),
                "gate": review_gate(draft["rules"], reports), "accepted": accepted, "operations": operations}

    def source_runs(self, source_id):
        require_uuid(source_id)
        with self.db.connection() as conn:
            return conn.execute("""
                SELECT o.operation_id,o.operation_type,o.status,o.updated_at,
                       s.body#>>'{source_document,review,draft_id}' AS review_draft_id,
                       coalesce(link.draft_id,d.draft_id) AS draft_id
                FROM resume_import_operations link JOIN run_operations o USING(operation_id)
                JOIN run_snapshots s ON s.snapshot_id=o.snapshot_id
                LEFT JOIN resume_review_drafts d ON d.parse_operation_id=o.operation_id
                WHERE link.source_artifact_id=%s ORDER BY o.created_at DESC
                """, (source_id,)).fetchall()


def same_input(body, saved):
    return checksum({key: value for key, value in body.items() if key != "generated_at"}) == checksum(
        {key: value for key, value in saved.items() if key != "generated_at"}
    )


class PostgresResumeOperationWriter:
    def __init__(self, db, persist_operation):
        self.db, self.persist_operation = db, persist_operation

    def launch(self, artifact_id, draft_id, snapshot, operation):
        with self.db.connection(write=True) as conn:
            key = "resume-import-operation/" + operation.operation_id
            conn.execute("SELECT pg_advisory_xact_lock(hashtextextended(%s,0))", (key,))
            existing = conn.execute("""
                SELECT r.body, o.source_artifact_id::text, o.draft_id::text
                FROM resume_import_operations o JOIN run_snapshots r USING(operation_id)
                WHERE o.operation_id=%s
                """, (operation.operation_id,)).fetchone()
            if existing is not None:
                if ((artifact_id, draft_id) != (existing["source_artifact_id"], existing["draft_id"])
                        or not same_input(json.loads(snapshot.body_json), existing["body"])):
                    raise ApplicationError("REQUEST_MISMATCH", "Запрос уже запустил операцию с другими входами.", 409)
                return operation.operation_id
            if draft_id:
                lock_draft(conn, draft_id)
                require_current(successor(conn, draft_id))
                if accepted_input(conn, draft_id):
                    raise ApplicationError("VERSION_IMMUTABLE", "Уточните сведения в новой редакции.", 409)
            self.persist_operation(conn, snapshot, operation)
            conn.execute("""
                INSERT INTO resume_import_operations(operation_id,source_artifact_id,draft_id)
                VALUES (%s,%s,%s)
                """, (operation.operation_id, artifact_id, draft_id))
            return operation.operation_id


def store_resume_result(conn, operation_id, attempt_id, snapshot_body, payload):
    link = conn.execute("""
        SELECT source_artifact_id::text, draft_id::text FROM resume_import_operations WHERE operation_id=%s
        """, (operation_id,)).fetchone()
    if not link:
        raise ApplicationError("EXECUTOR_RESPONSE_INVALID", "Ответ не связан с операцией импорта.")
    if snapshot_body["operation_kind"] == REVIEW_OPERATION:
        draft_id = link["draft_id"]
        lock_draft(conn, draft_id)
        doc = snapshot_body["source_document"]
        report = semantic_review(doc, snapshot_body["effective_rules"], payload, "llm")
        executor = snapshot_body["executor"]
        report["executor"] = {key: executor[key] for key in ("model", "connection_id", "revision_id")}
        report["attempt_id"] = attempt_id
        insert_report(conn, draft_id, attempt_id, report, executor["model"], operation_id)
        return
    if snapshot_body["operation_kind"] != PARSE_OPERATION:
        raise ApplicationError("EXECUTOR_RESPONSE_INVALID", "Ответ не связан с операцией разбора.")
    source_id = link["source_artifact_id"]
    source = snapshot_body["source_files"][0]
    result = parse_resume(payload, snapshot_body["definition"], source_id,
                          source["provenance"], snapshot_body["source_document"]["text"])
    insert_draft(conn, snapshot_body["definition"], result.document, source_id, snapshot_body["effective_rules"],
                 result.questions, source["missing_pages"], parse_operation_id=operation_id)


class PostgresResumeReviewWriter:
    def __init__(self, db, append_version):
        self.db, self.append_version = db, append_version

    def revise(self, previous_id, document, questions):
        with self.db.connection(write=True) as conn:
            lock_draft(conn, previous_id)
            previous = load_draft(conn, previous_id)
            require_current(successor(conn, previous_id))
            accepted = accepted_input(conn, previous_id)
            parent = accepted["version_id"] if accepted else previous["parent_version_id"]
            insert_draft(conn, previous["definition"], document, previous["source_artifact_id"],
                         previous["rules"], questions, previous["missing_pages"],
                         previous_draft_id=previous_id, parent_version_id=parent)
        return document["version_id"]

    def record_human(self, draft_id, report_id, report, audit):
        with self.db.connection(write=True) as conn:
            conn.execute("SELECT pg_advisory_xact_lock(hashtextextended(%s,0))", ("resume-report/" + report_id,))
            lock_draft(conn, draft_id)
            existing = conn.execute("SELECT draft_id::text,body FROM resume_input_reports WHERE report_id=%s",
                                    (report_id,)).fetchone()
            if existing:
                if existing["draft_id"] != draft_id or checksum(existing["body"]) != checksum(report):
                    raise ApplicationError("REQUEST_MISMATCH", "Идентификатор уже принадлежит другому отчёту.", 409)
                return
            require_current(successor(conn, draft_id))
            if accepted_input(conn, draft_id):
                raise ApplicationError("VERSION_IMMUTABLE", "Уточните сведения в новой редакции.", 409)
            insert_report(conn, draft_id, report_id, report, audit.actor)

    def accept(self, version, decision_id, review_hash, acknowledge_weak):
        draft_id = version.version_id
        with self.db.connection(write=True) as conn:
            conn.execute("SELECT pg_advisory_xact_lock(hashtextextended(%s,0))", ("resume-decision/" + decision_id,))
            lock_draft(conn, draft_id)
            if conn.execute("SELECT 1 FROM deleted_resume_versions WHERE version_id=%s", (draft_id,)).fetchone():
                raise ApplicationError("VERSION_NOT_FOUND", "Версия удалена.", 404)
            accepted = accepted_input(conn, draft_id)
            if accepted:
                saved = conn.execute("SELECT reason FROM resume_versions WHERE version_id=%s", (draft_id,)).fetchone()
                if ((str(accepted["decision_id"]), accepted["review_hash"], accepted["acknowledged_weak"], saved["reason"])
                        != (decision_id, review_hash, acknowledge_weak, version.audit.reason)):
                    raise ApplicationError("REQUEST_MISMATCH", "Исходная редакция уже принята другим решением.", 409)
                return draft_id
            if conn.execute("SELECT 1 FROM accepted_resume_inputs WHERE decision_id=%s", (decision_id,)).fetchone():
                raise ApplicationError("REQUEST_MISMATCH", "Решение уже относится к другой редакции.", 409)
            require_current(successor(conn, draft_id))
            draft = load_draft(conn, draft_id)
            draft["reports"] = latest_reports(conn, draft_id, None)
            gate = acceptance_gate(draft, review_hash, acknowledge_weak)
            self.append_version(conn, version)
            conn.execute("""
                INSERT INTO accepted_resume_inputs(version_id,draft_id,decision_id,review_hash,gate,report_ids,acknowledged_weak)
                VALUES (%s,%s,%s,%s,%s,%s,%s)
                """, (draft_id, draft_id, decision_id, review_hash, gate,
                      [report["report_id"] for report in draft["reports"].values()], acknowledge_weak))
            return draft_id
