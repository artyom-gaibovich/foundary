"""Корень сборки приложения: конкретные адаптеры подставляются только здесь."""

from dataclasses import dataclass
from foundary.common import ApplicationError
from foundary.resumes.application.accept import AcceptVersionUseCase
from foundary.resumes.application.accept_result import AcceptResumeResultUseCase
from foundary.resumes.application.read import ReadVersionsUseCase
from foundary.resumes.infrastructure.postgres import PostgresVersionReader, PostgresVersionWriter
from foundary.resumes.domain.validation import validate_definition
from foundary.runs.domain.snapshot import safe_context
from foundary.settings.application.revisions import SaveSettingsUseCase, ReadSettingsUseCase
from foundary.settings.application.imported import ReadImportedSettingsUseCase
from foundary.settings.application.workspaces import CheckSettingsUseCase, EditSettingsUseCase, QuerySettingsUseCase, ResolveSettingsUseCase, ReuseRuleUseCase
from foundary.settings.infrastructure.workspaces import PostgresImportedSettingsReader, PostgresWorkspaceReader, PostgresWorkspaceWriter
from foundary.settings.infrastructure.postgres import PostgresSettingsWriter, PostgresSettingsReader
from foundary.runs.application.context import SaveSnapshotUseCase, SaveArtifactUseCase, ReadContextUseCase, ReadUnavailableUseCase
from foundary.runs.infrastructure.postgres import PostgresSnapshotWriter, PostgresArtifactWriter, PostgresRunReader
from foundary.runs.application.acceptance import DeliverAcceptanceEventsUseCase
from foundary.runs.application.execution import (
    CancelOperationUseCase, DecideOperationUseCase, PrepareOperationUseCase, ReadOperationsUseCase,
    RetryOperationUseCase, StageQueue,
)
from foundary.runs.infrastructure.acceptance import PostgresAcceptanceOutbox
from foundary.runs.infrastructure.execution import PostgresOperationCommands, PostgresStageQueue
from foundary.runs.infrastructure.execution_read import PostgresOperationReader
from foundary.files.application.artifacts import SaveFileUseCase, ReadFileUseCase
from foundary.files.infrastructure.local import LocalFileWriter, LocalFileReader
from foundary.demand.application.vacancies import ReadVacanciesUseCase
from foundary.demand.infrastructure.clickhouse import ClickHouseVacancyReader


def validate_settings(kind, revision_id, definition_id, body):
    if kind not in {"structure", "rules", "profile", "profession"} or not isinstance(body, dict):
        raise ApplicationError("SETTINGS_KIND_UNSUPPORTED", "Неподдержанный вид профессиональных настроек.")
    safe_context(body)
    if kind == "structure":
        validate_definition(body)
        if body["revision_id"] != revision_id or body["definition_id"] != definition_id:
            raise ApplicationError("REVISION_CONFLICT", "Идентификаторы редакции не совпадают с содержимым.", 409)


@dataclass(frozen=True)
class Services:
    accept_version: AcceptVersionUseCase
    read_versions: ReadVersionsUseCase
    save_settings: SaveSettingsUseCase
    read_settings: ReadSettingsUseCase
    edit_settings: EditSettingsUseCase
    check_settings: CheckSettingsUseCase
    query_settings: QuerySettingsUseCase
    resolve_settings: ResolveSettingsUseCase
    reuse_rule: ReuseRuleUseCase
    read_imported_settings: ReadImportedSettingsUseCase
    save_snapshot: SaveSnapshotUseCase
    save_artifact: SaveArtifactUseCase
    read_context: ReadContextUseCase
    save_file: SaveFileUseCase
    read_file: ReadFileUseCase
    read_vacancies: ReadVacanciesUseCase
    read_unavailable: ReadUnavailableUseCase
    prepare_operation: PrepareOperationUseCase
    read_operations: ReadOperationsUseCase
    cancel_operation: CancelOperationUseCase
    retry_operation: RetryOperationUseCase
    decide_operation: DecideOperationUseCase
    stage_queue: StageQueue
    deliver_acceptance_events: DeliverAcceptanceEventsUseCase


def build_services(db, files_root):
    settings = PostgresSettingsReader(db)
    reader = PostgresVersionReader(db)
    workspaces = PostgresWorkspaceReader(db)
    edit_settings = EditSettingsUseCase(workspaces, PostgresWorkspaceWriter(db))
    run_reader = PostgresRunReader(db)
    commands = PostgresOperationCommands(db)
    version_writer = PostgresVersionWriter(db)
    return Services(
        accept_version=AcceptVersionUseCase(settings, version_writer, reader),
        read_versions=ReadVersionsUseCase(reader),
        save_settings=SaveSettingsUseCase(PostgresSettingsWriter(db), validate_settings),
        read_settings=ReadSettingsUseCase(settings),
        edit_settings=edit_settings,
        check_settings=CheckSettingsUseCase(),
        query_settings=QuerySettingsUseCase(workspaces),
        resolve_settings=ResolveSettingsUseCase(workspaces),
        reuse_rule=ReuseRuleUseCase(workspaces, edit_settings),
        read_imported_settings=ReadImportedSettingsUseCase(PostgresImportedSettingsReader(db)),
        save_snapshot=SaveSnapshotUseCase(PostgresSnapshotWriter(db)),
        save_artifact=SaveArtifactUseCase(PostgresArtifactWriter(db)),
        read_context=ReadContextUseCase(run_reader),
        save_file=SaveFileUseCase(LocalFileWriter(db, files_root)),
        read_file=ReadFileUseCase(LocalFileReader(db, files_root)),
        read_vacancies=ReadVacanciesUseCase(ClickHouseVacancyReader()),
        read_unavailable=ReadUnavailableUseCase(run_reader),
        prepare_operation=PrepareOperationUseCase(commands),
        read_operations=ReadOperationsUseCase(PostgresOperationReader(db)),
        cancel_operation=CancelOperationUseCase(commands),
        retry_operation=RetryOperationUseCase(commands),
        decide_operation=DecideOperationUseCase(commands),
        stage_queue=PostgresStageQueue(db),
        deliver_acceptance_events=DeliverAcceptanceEventsUseCase(
            PostgresAcceptanceOutbox(db), AcceptResumeResultUseCase(settings, version_writer, reader),
        ),
    )
