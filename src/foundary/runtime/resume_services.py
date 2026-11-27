"""Сборка сценариев импорта резюме."""

from dataclasses import dataclass
import json

from foundary.common import ApplicationError, canonical
from foundary.files.infrastructure.local import LocalFileReader, LocalFileWriter
from foundary.files.infrastructure.resume_exports import PostgresResumeExports
from foundary.resumes.application.export import ResumeExport
from foundary.resumes.application.parse import ParseResumeUseCase
from foundary.resumes.application.review import (
    AcceptResumeUseCase, RecordHumanReviewUseCase, ReviewResumeUseCase, ReviseResumeUseCase,
)
from foundary.resumes.application.workspace import WorkspaceReader, WorkspaceWriter
from foundary.resumes.infrastructure.workspace import PostgresResumeWorkspaceReader, PostgresResumeWorkspaceWriter
from foundary.resumes.application.sources import ExtractResumeSourceUseCase, ImportResumeSourceUseCase
from foundary.resumes.domain.input_review import SOURCE_QUALITY
from foundary.resumes.infrastructure.extraction_worker import IsolatedResumeTextExtractor
from foundary.resumes.infrastructure.export_formats import ExportFormats
from foundary.resumes.infrastructure.intake import (
    PostgresResumeIntakeReader, PostgresResumeOperationWriter, PostgresResumeReviewWriter,
)
from foundary.resumes.infrastructure.postgres import PostgresVersionReader, PostgresVersionWriter
from foundary.resumes.infrastructure.sources import PostgresExtractionResults, PostgresResumeSources
from foundary.runtime.design_services import ConnectedStageExecutor, Transaction, persist_operation
from foundary.settings.application.workspaces import ResolveInput, ResolveSettingsUseCase
from foundary.settings.infrastructure.workspaces import PostgresWorkspaceReader
from foundary.settings.infrastructure.postgres import PostgresSettingsReader


class ResumeReviewSettings:
    def __init__(self, db):
        self.db = db

    def definition_and_rules(self, profession_id, structure_revision_id, target):
        with self.db.connection() as conn:
            conn.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY")
            workspaces = PostgresWorkspaceReader(Transaction(conn))
            workspace = workspaces.workspace(profession_id)
            active = workspace["active"]
            if workspace["kind"] != "profession" or not active:
                raise ApplicationError("STRUCTURE_NOT_READY", "Утвердите структуру направления в настройках.")
            if str(active["revision_id"]) != structure_revision_id:
                raise ApplicationError("REVISION_CONFLICT", "Активная структура изменилась. Выберите её заново.", 409)
            definition = active["body"]["structure"]
            context = {"mode": "niche", "stage": "input_review", "role": target or None}
            resolution = json.loads(ResolveSettingsUseCase(workspaces).execute(
                ResolveInput(profession_id, None, "balance", None, canonical(context), (), "[]", None, "[]"),
            ))
        entries = {entry["rule"]["rule_id"]: entry["rule"] for entry in resolution["effective_rules"]}
        checks = {
            check["rule_id"]: {
                "rule_id": check["rule_id"], "method": check["method"], "detector": check.get("detector"),
                "statement": entries.get(check["rule_id"], {}).get("statement") or
                             f"Оцените сведения по правилу {check['rule_id']} выбранной структуры.",
                "severity": entries.get(check["rule_id"], {}).get("severity", "required"),
                "revision_id": entries.get(check["rule_id"], {}).get("revision_id", structure_revision_id),
                "parameters": entries.get(check["rule_id"], {}).get("parameters", {}),
            }
            for check in definition["checks"]
        }
        cap = entries["MAX-SKILLS"]
        checks.setdefault("MAX-SKILLS", {
            **{key: cap[key] for key in ("rule_id", "revision_id", "statement", "severity", "detector", "parameters")},
            "method": cap["check_method"],
        })
        if not any(check["method"] in {"llm", "human", "mixed"} for check in checks.values()):
            checks[SOURCE_QUALITY["rule_id"]] = SOURCE_QUALITY
        for check in checks.values():
            if check["detector"] == "skill_cap" and "max_skills" not in check["parameters"]:
                raise ApplicationError("STRUCTURE_NOT_READY", f"Настройте предел навыков для правила {check['rule_id']}.")
        return definition, list(checks.values())


@dataclass(frozen=True)
class ResumeServices:
    sources: PostgresResumeSources
    import_source: ImportResumeSourceUseCase
    extract_source: ExtractResumeSourceUseCase
    parse: ParseResumeUseCase
    intake: PostgresResumeIntakeReader
    revise: ReviseResumeUseCase
    review: ReviewResumeUseCase
    record_human: RecordHumanReviewUseCase
    accept: AcceptResumeUseCase
    exports: ResumeExport
    workspace_reader: WorkspaceReader
    workspace_writer: WorkspaceWriter


def resume_services(db, files_root, freeze, availability):
    sources = PostgresResumeSources(db)
    executor = ConnectedStageExecutor(freeze, availability)
    operations = PostgresResumeOperationWriter(db, persist_operation)
    intake = PostgresResumeIntakeReader(db)
    review_writes = PostgresResumeReviewWriter(db, PostgresVersionWriter.insert)
    return ResumeServices(
        sources,
        ImportResumeSourceUseCase(LocalFileWriter(db, files_root), sources),
        ExtractResumeSourceUseCase(sources, LocalFileReader(db, files_root), PostgresExtractionResults(db),
                                   IsolatedResumeTextExtractor()),
        ParseResumeUseCase(sources, ResumeReviewSettings(db), executor, operations, intake),
        intake, ReviseResumeUseCase(intake, review_writes), ReviewResumeUseCase(intake, executor, operations),
        RecordHumanReviewUseCase(intake, review_writes), AcceptResumeUseCase(intake, review_writes),
        ResumeExport(PostgresVersionReader(db), PostgresSettingsReader(db), ExportFormats(),
                     PostgresResumeExports(db, files_root)),
        PostgresResumeWorkspaceReader(db), PostgresResumeWorkspaceWriter(db),
    )
