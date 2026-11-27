"""Согласованное чтение входов адаптации из прикладного хранилища."""

import json
from psycopg.types.json import Jsonb

from foundary.common import ApplicationError, canonical, view_json
from foundary.demand.infrastructure.postgres import PostgresDemandStore
from foundary.resumes.application.adaptation import (
    GENERATION_KIND, PrepareAdaptationPlanUseCase, fingerprint,
)
from foundary.resumes.application.adaptation_inputs import (
    AdaptationInputs, AdaptationSelection, PrepareAdaptationInputs, PrepareAdaptationInputsUseCase,
    freeze_inputs, source_review_blocked,
)
from foundary.resumes.application.adaptation_refinement import RefineAdaptationUseCase, RegenerateAdaptationUseCase
from foundary.resumes.domain.adaptation_plan import OPERATION_KIND
from foundary.resumes.infrastructure.adaptation_review import insert_report, require_adaptation_review
from foundary.resumes.infrastructure.postgres import PostgresVersionReader
from foundary.resumes.infrastructure.workspace import active_source
from foundary.runs.application.connections import FreezeConnectionUseCase
from foundary.runs.infrastructure.connections import PostgresConnectionReader
from foundary.runs.infrastructure.execution import PostgresStageQueue
from foundary.runs.infrastructure.postgres import PostgresArtifactWriter
from foundary.runtime.design_services import Transaction, persist_operation
from foundary.settings.application.workspaces import ResolveInput, ResolveSettingsUseCase
from foundary.settings.infrastructure.postgres import PostgresSettingsReader
from foundary.settings.infrastructure.workspaces import SETTINGS_LOCK, PostgresWorkspaceReader


class PostgresAdaptationInputs:
    def __init__(self, db):
        self.db = db

    def read(self, selection):
        with self.db.connection() as conn:
            conn.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY")
            return self.read_in_transaction(conn, selection)

    @staticmethod
    def read_in_transaction(conn, selection):
        transaction = Transaction(conn)
        review = conn.execute("""
            SELECT i.decision_id,i.review_hash,i.gate,i.report_ids,i.acknowledged_weak,
                   f.provenance->>'target' AS source_target
            FROM accepted_resume_inputs i JOIN resume_review_drafts d ON d.draft_id=i.draft_id
            LEFT JOIN file_artifacts f ON f.artifact_id=d.source_artifact_id WHERE i.version_id=%s
            """, (selection.source_version_id,)).fetchone()
        if review is None:
            raise source_review_blocked()
        root_id = active_source(conn, selection.source_version_id)
        version = PostgresVersionReader(transaction).get(selection.source_version_id)
        definition = PostgresSettingsReader(transaction).get(version["structure_revision_id"])["body"]
        demand = PostgresDemandStore(transaction).snapshot(selection.demand_snapshot_id)
        settings = PostgresWorkspaceReader(transaction).active_workspaces()
        executor = FreezeConnectionUseCase(PostgresConnectionReader(transaction)).execute(selection.connection_id)
        refs = [source["artifact_ref"] for source in version["body"]["sources"]]
        files = conn.execute("""
            SELECT artifact_id, checksum, byte_size, media_type FROM file_artifacts
            WHERE version_id = %s OR artifact_id::text = ANY(%s) ORDER BY artifact_id
            """, (selection.source_version_id, refs)).fetchall()
        head = conn.execute("""
            SELECT version_id FROM resume_workspace_documents JOIN accepted_resume_inputs USING (version_id)
            WHERE root_id = %s AND NOT archived ORDER BY accepted_at DESC, version_id DESC LIMIT 1
            """, (root_id,)).fetchone()
        demand_head = PostgresDemandStore(transaction).read(demand["workspace_id"])["revision"]
        workspace = frozen_workspace(conn, definition, demand["body"], root_id, selection.source_version_id)
        return AdaptationInputs(
            version["body"], version["checksum"], json.loads(view_json(review)), json.loads(view_json(files)),
            definition, settings, {**demand["body"], "snapshot_id": selection.demand_snapshot_id,
                                   "checksum": demand["checksum"], "workspace_id": str(demand["workspace_id"]),
                                   "revision": demand["revision"]}, executor, str(head["version_id"]), demand_head, workspace,
        )


def frozen_workspace(conn, definition, demand, root_id, input_id):
    goal = conn.execute("SELECT * FROM resume_workspace_target(%s)",
                        (Jsonb({"definition": definition, "demand": demand}),)).fetchone()
    return {"root_id": root_id, "input_version_id": input_id, **goal}


def adaptation_input_id(body):
    return body["adaptation"].get("workspace", {}).get("input_version_id") or body["adaptation"]["selection"]["source_version_id"]


class PostgresAdaptationPlans:
    def __init__(self, db):
        self.db = db

    def save(self, snapshot, plan, operation, manual_result=None):
        with self.db.connection(write=True) as conn:
            body = json.loads(snapshot.body_json)
            active_source(conn, adaptation_input_id(body), lock=True)
            refinement = body["adaptation"].get("refinement")
            if refinement:
                check_refinement_base(conn, refinement)
            persist_operation(conn, snapshot, operation)
            PostgresArtifactWriter(Transaction(conn)).append(plan)
            if manual_result:
                queue = PostgresStageQueue(Transaction(conn), store_adaptation_result=insert_report)
                lease = queue.claim("local_operator", (GENERATION_KIND,), operation_id=operation.operation_id)
                queue.start(lease.authority)
                queue.complete(lease.authority, manual_result)


def base_record(conn, operation_id, expected_revision, *, lock=False):
    row = conn.execute("""
        SELECT o.status,o.revision,s.input,s.result_id,c.body AS snapshot,r.body AS result,
               review.body AS review,v.body AS accepted,v.version_id AS accepted_id,a.status AS attempt_status
        FROM run_operations o JOIN run_snapshots c USING(snapshot_id)
        JOIN run_stages s ON s.operation_id=o.operation_id LEFT JOIN run_results r USING(result_id)
        LEFT JOIN run_attempts a ON a.attempt_id=s.result_id LEFT JOIN adaptation_reviews review USING(result_id)
        LEFT JOIN run_acceptance_events e ON e.operation_id=o.operation_id
        LEFT JOIN resume_versions v ON v.version_id=e.version_id
        WHERE o.operation_id=%s AND o.operation_type=%s
        """ + (" FOR SHARE OF o" if lock else ""), (operation_id, OPERATION_KIND)).fetchone()
    if not row or row["revision"] != expected_revision or row["status"] in {"cancel_requested", "cancelled"}:
        raise ApplicationError("REVISION_CONFLICT", "Операция изменилась. Откройте её текущую редакцию.", 409)
    return row


def check_refinement_base(conn, refinement):
    row = base_record(conn, refinement["base_operation_id"], refinement["base_revision"], lock=True)
    if str(row["result_id"]) != refinement["base_result_id"] or row["attempt_status"] != "succeeded":
        raise ApplicationError("REVISION_CONFLICT", "Редакция результата для доработки изменилась.", 409)


class PostgresAdaptationResults:
    def __init__(self, db):
        self.db = db

    def options(self, demand_id=None):
        with self.db.connection() as conn:
            sources = conn.execute("""
                SELECT v.version_id, v.accepted_at, i.gate, f.provenance->>'candidate_label' AS label,
                       COALESCE(r.body->'structure'->>'label',r.body->>'label') AS profession
                FROM accepted_resume_inputs i JOIN resume_versions v USING(version_id)
                JOIN resume_workspace_documents workspace ON workspace.version_id=v.version_id AND NOT workspace.archived
                JOIN settings_revisions r ON r.revision_id=v.structure_revision_id
                JOIN resume_review_drafts d ON d.draft_id=i.draft_id
                LEFT JOIN file_artifacts f ON f.artifact_id=d.source_artifact_id
                ORDER BY v.accepted_at DESC, v.version_id LIMIT 500
                """).fetchall()
            demand = conn.execute("""
                SELECT s.snapshot_id,s.created_at,s.revision,s.workspace_id,body->>'mode' AS mode,
                       COALESCE(body#>>'{selection,name}', NULLIF(body#>>'{input,filters,search_query}',''),
                                body#>>'{vacancies,0,title}') AS label
                FROM demand_snapshots s
                ORDER BY (s.snapshot_id IS NOT DISTINCT FROM %s::uuid) DESC, s.created_at DESC, s.snapshot_id LIMIT 500
                """, (demand_id,)).fetchall()
        return {"sources": sources, "demand": demand}

    def base(self, operation_id, expected_revision):
        with self.db.connection() as conn:
            row = base_record(conn, operation_id, expected_revision)
            body = row["snapshot"]
            input_id = str(row["accepted_id"]) if row["accepted_id"] else adaptation_input_id(body)
            workspace = body["adaptation"].get("workspace")
            if workspace is None:
                source = adaptation_input_id(body)
                origin = conn.execute("SELECT root_id::text FROM resume_workspace_versions WHERE version_id=%s",
                                      (source,)).fetchone()
                workspace = frozen_workspace(conn, body["definition"], body["demand"], origin["root_id"], source)
        document = row["accepted"] or (row["result"]["payload"]["document"] if row["result"] else None)
        return {"document": document, "snapshot": body, "plan": row["input"]["plan"],
                "workspace": {**workspace, "input_version_id": input_id},
                "result_id": str(row["result_id"]) if row["result_id"] else None,
                "additions": row["review"]["additions"] if row["review"] else []}


class AdaptationRules:
    @staticmethod
    def resolve(settings, profession_id, context, selection, operation_id):
        class ActiveWorkspaces:
            def active_workspaces(self):
                return settings

        resolver = ResolveSettingsUseCase(ActiveWorkspaces())
        return json.loads(resolver.execute(ResolveInput(
            profession_id, selection.profile_id, selection.profile, selection.policy, canonical(context),
            (), selection.one_off_json, operation_id, selection.semantic_reviews_json,
        )))


class AdaptationDecisions:
    def __init__(self, availability):
        self.availability = availability

    def check(self, conn, operation, stage, context, result, decision):
        if decision.action == "reject":
            return
        if result is not None:
            require_adaptation_review(conn, operation, context, result)
            return
        plan = stage["input"]["plan"]
        selection = json.loads(decision.selection_json)
        if selection != {"plan_id": plan["plan_id"], "approval_hash": plan["approval_hash"]}:
            raise stale_plan()
        body = context["body"]
        active_source(conn, adaptation_input_id(body), lock=True)
        refinement = body["adaptation"].get("refinement")
        if refinement:
            check_refinement_base(conn, refinement)
            self.availability.require_ready(body["executor"], (GENERATION_KIND,))
            return
        # Удерживаем редакции от изменения до записи решения о запуске.
        conn.execute("SELECT pg_advisory_xact_lock_shared(%s)", (SETTINGS_LOCK,))
        conn.execute("SELECT 1 FROM demand_workspaces WHERE workspace_id=%s FOR SHARE", (body["demand"]["workspace_id"],))
        conn.execute("LOCK TABLE accepted_resume_inputs IN SHARE MODE")
        conn.execute("SELECT 1 FROM model_connections WHERE connection_id=%s FOR SHARE", (body["executor"]["connection_id"],))
        current_selection = AdaptationSelection(**body["adaptation"]["selection"])
        command = PrepareAdaptationInputs(current_selection, str(operation["operation_id"]),
                                          str(context["snapshot_id"]), context["actor"], context["reason"])
        try:
            current_inputs = PostgresAdaptationInputs.read_in_transaction(conn, current_selection)
            current = freeze_inputs(command, current_inputs, AdaptationRules())
        except ApplicationError as error:
            raise stale_plan(error.details) from None
        current_body = json.loads(current.body_json)
        if "workspace" not in body["adaptation"]:
            current_body["adaptation"].pop("workspace")
        if fingerprint(current_body) != fingerprint(body):
            raise stale_plan()
        self.availability.require_ready(body["executor"], (GENERATION_KIND,))


def stale_plan(details=()):
    return ApplicationError("PLAN_STALE", "Входы плана изменились. Подготовьте и подтвердите новый план.",
                            409, details=details)


def adaptation_services(db, availability):
    results, writer = PostgresAdaptationResults(db), PostgresAdaptationPlans(db)
    prepare = PrepareAdaptationPlanUseCase(PrepareAdaptationInputsUseCase(PostgresAdaptationInputs(db), AdaptationRules()), writer)
    return (prepare, RefineAdaptationUseCase(results, writer), RegenerateAdaptationUseCase(results, prepare),
            AdaptationDecisions(availability), results)
