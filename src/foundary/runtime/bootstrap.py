"""Корень сборки приложения: конкретные адаптеры подставляются только здесь."""

from dataclasses import dataclass
from functools import partial
import os
from collections.abc import Callable
from foundary.runs.application.connections import (
    CheckConnectionUseCase, ConnectionAvailability, EditConnectionUseCase, FreezeConnectionUseCase,
    ReadConnectionsUseCase,
)
from foundary.runs.domain.connection import CODEX, PROVIDER
from foundary.runs.domain.model_result import SUPPORTED_KINDS
from foundary.runs.infrastructure.connections import (
    PostgresConnectionReader, PostgresConnectionWriter, PostgresRunnerReader, PostgresRunnerWriter,
)
from foundary.runs.infrastructure.execution_logging import execution_transaction
from foundary.runs.infrastructure.model_provider import OpenAIChatProvider
from foundary.runs.infrastructure.vault import LocalCredentialVault
from foundary.runs.infrastructure.worker import StageWorker
from foundary.runtime.design_services import design_services
from foundary.runtime.resume_services import ResumeServices, resume_services
from foundary.runtime.adaptation_services import PostgresAdaptationResults, adaptation_services
from foundary.resumes.application.adaptation import PrepareAdaptationPlanUseCase
from foundary.resumes.application.adaptation_refinement import RefineAdaptationUseCase, RegenerateAdaptationUseCase
from foundary.resumes.infrastructure.adaptation_review import PostgresAdaptationReviews, insert_report
from foundary.common import ApplicationError
from foundary.demand.application.vacancy_matches import MatchWorker
from foundary.demand.infrastructure.matches import MatchStore
from foundary.demand.infrastructure.web_push import WebPush
from foundary.resumes.application.accept import AcceptVersionUseCase
from foundary.resumes.application.accept_result import AcceptResumeResultUseCase
from foundary.resumes.application.read import ReadVersionsUseCase
from foundary.resumes.infrastructure.postgres import PostgresVersionReader, PostgresVersionWriter
from foundary.resumes.infrastructure.intake import store_resume_result
from foundary.resumes.infrastructure.admission import require_reviewed_source
from foundary.resumes.domain.validation import validate_definition
from foundary.runs.domain.snapshot import safe_context
from foundary.settings.application.revisions import SaveSettingsUseCase, ReadSettingsUseCase
from foundary.settings.application.imported import ReadImportedSettingsUseCase
from foundary.settings.application.design_session import ReadDesignUseCase, SaveDesignMessageUseCase, StartDesignUseCase
from foundary.settings.application.design_interview import RunDesignUseCase
from foundary.settings.application.design_proposal import ApproveDesignUseCase, CheckDesignUseCase
from foundary.settings.infrastructure.design_proposal import store_design_result
from foundary.settings.infrastructure.design_session import PostgresDesignMessageWriter, PostgresDesignReader, PostgresDesignSessionWriter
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
from foundary.runs.infrastructure.execution import (
    PostgresOperationCommands, PostgresOperationPreparationReader, PostgresStageQueue,
)
from foundary.runs.infrastructure.execution_read import PostgresOperationReader
from foundary.files.application.artifacts import SaveFileUseCase, ReadFileUseCase
from foundary.files.infrastructure.local import LocalFileWriter, LocalFileReader
from foundary.demand.application.resume_worker import ResumeWorker
from foundary.demand.infrastructure.resume_queue import ResumeQueue
from foundary.demand.infrastructure.resume_hh import ResumeSource
from foundary.demand.infrastructure.resume_catalog import ResumeCatalog
from foundary.demand.application.collection import VacancyCollectionWorker
from foundary.demand.application.collection_extraction import DirectionExtraction, VacancyExtraction
from foundary.demand.application.manual_extraction import ManualExtraction, ManualExtractionWorker
from foundary.demand.infrastructure.collection_catalog import ClickHouseCollectionCatalog
from foundary.demand.infrastructure.collection_hh import HhCollectionSource, HhSignedInVacancyReader
from foundary.demand.infrastructure.collection_store import PostgresCollectionStore
from foundary.demand.infrastructure.manual_extraction import PostgresManualExtractionStore
from foundary.demand.application.vacancies import ReadVacanciesUseCase
from foundary.demand.application.workspaces import DemandWorkspaces
from foundary.demand.infrastructure.clickhouse import ClickHouseVacancyReader
from foundary.demand.infrastructure.extraction_prompts import PostgresExtractionPrompts
from foundary.demand.infrastructure.hh import HhVacancyReader
from foundary.demand.infrastructure.postgres import PostgresDemandStore
from foundary.employer.application.follow_up import SaveLetterUseCase, StartFollowUpUseCase
from foundary.employer.application.publication import PreparePublicationUseCase, ReviewPublicationUseCase, SendPublicationUseCase
from foundary.employer.infrastructure.follow_up import PostgresFollowUpReader, PostgresFollowUpWriter
from foundary.employer.infrastructure.hh import HhBrowser
from foundary.employer.infrastructure.publication import PostgresPublicationReader, PostgresPublicationWriter
from foundary.runtime.design_services import ConnectedStageExecutor, Transaction, persist_operation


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
    follow_up_reader: PostgresFollowUpReader
    start_follow_up: StartFollowUpUseCase
    save_letter: SaveLetterUseCase
    hh_browser: HhBrowser
    publication_reader: PostgresPublicationReader
    publication_writer: PostgresPublicationWriter
    prepare_publication: PreparePublicationUseCase
    send_publication: SendPublicationUseCase
    review_publication: ReviewPublicationUseCase
    resume_import: ResumeServices
    prepare_adaptation_plan: PrepareAdaptationPlanUseCase
    refine_adaptation: RefineAdaptationUseCase
    regenerate_adaptation: RegenerateAdaptationUseCase
    adaptation_results: PostgresAdaptationResults
    adaptation_reviews: PostgresAdaptationReviews
    accept_version: AcceptVersionUseCase
    read_versions: ReadVersionsUseCase
    save_settings: SaveSettingsUseCase
    read_settings: ReadSettingsUseCase
    edit_settings: EditSettingsUseCase
    check_settings: CheckSettingsUseCase
    query_settings: QuerySettingsUseCase
    resolve_settings: ResolveSettingsUseCase
    reuse_rule: ReuseRuleUseCase
    read_design: ReadDesignUseCase
    start_design: StartDesignUseCase
    save_design_message: SaveDesignMessageUseCase
    run_design: RunDesignUseCase
    check_design: CheckDesignUseCase
    approve_design: ApproveDesignUseCase
    read_imported_settings: ReadImportedSettingsUseCase
    save_snapshot: SaveSnapshotUseCase
    save_artifact: SaveArtifactUseCase
    read_context: ReadContextUseCase
    save_file: SaveFileUseCase
    read_file: ReadFileUseCase
    read_vacancies: ReadVacanciesUseCase
    demand: DemandWorkspaces
    manual_extraction: ManualExtraction
    vacancy_matches: MatchStore
    vacancy_push: WebPush
    resume_catalog: ResumeCatalog
    resume_queue: ResumeQueue
    resume_source: ResumeSource
    collection: PostgresCollectionStore
    collection_connection: Callable
    read_unavailable: ReadUnavailableUseCase
    prepare_operation: PrepareOperationUseCase
    read_operations: ReadOperationsUseCase
    cancel_operation: CancelOperationUseCase
    retry_operation: RetryOperationUseCase
    decide_operation: DecideOperationUseCase
    stage_queue: StageQueue
    deliver_acceptance_events: DeliverAcceptanceEventsUseCase
    read_connections: ReadConnectionsUseCase
    edit_connection: EditConnectionUseCase
    check_connection: CheckConnectionUseCase
    runner_presence: PostgresRunnerReader
    runner_writer: PostgresRunnerWriter
    runner_queue: StageQueue


def build_provider(db, master_key_path=None):
    reader = PostgresConnectionReader(db)
    vault = LocalCredentialVault(master_key_path or os.environ.get("FOUNDARY_MASTER_KEY_FILE"))
    return reader, vault, OpenAIChatProvider(reader, vault)


def build_provider_worker(db, worker_id):
    _, _, provider = build_provider(db)
    queue = PostgresStageQueue(db, adapter_type=PROVIDER, store_design_result=store_design_result,
                               store_resume_result=store_resume_result, store_adaptation_result=insert_report)
    return StageWorker(queue, worker_id, dict.fromkeys(SUPPORTED_KINDS, provider))


def collection_connection(reader, connection_id):
    connection = FreezeConnectionUseCase(reader).execute(connection_id)
    if connection["adapter_type"] != PROVIDER:
        raise ApplicationError("COLLECTION_CONNECTION_INVALID", "Выберите подключение OpenAI-compatible.")
    return connection


def employer_source(queue):
    path = os.environ.get("FOUNDARY_EMPLOYER_SESSION_FILE", "secrets/hh_employer_session.json")
    return ResumeSource(path, queue.verified)


def build_resume_worker(db):
    queue = ResumeQueue(db)
    return ResumeWorker(queue, employer_source(queue), ResumeCatalog(db))


def build_collection_worker(db):
    connections, _, provider = build_provider(db)
    store = PostgresCollectionStore(db)
    demand = build_demand(db, ClickHouseVacancyReader())
    extraction = DirectionExtraction(store, demand.selection, demand.active_prompt,
                                     partial(collection_connection, connections), provider.generate)
    source = HhCollectionSource(os.environ.get("FOUNDARY_HH_SESSION_FILE", "secrets/admin-runtime/hh_session.json"))
    return VacancyCollectionWorker(store, source, ClickHouseCollectionCatalog(), extraction)


def build_manual_extraction_worker(db):
    _, _, provider = build_provider(db)
    extraction = VacancyExtraction(PostgresCollectionStore(db), provider.generate)
    return ManualExtractionWorker(PostgresManualExtractionStore(db), extraction, ClickHouseCollectionCatalog())


def build_match_worker(db):
    connections, _, provider = build_provider(db)
    return MatchWorker(
        MatchStore(db), PostgresVersionReader(db).get, PostgresDemandStore(db).selection,
        partial(collection_connection, connections), provider.generate, WebPush.from_environment(),
    )


def build_demand(db, vacancies):
    prompts = PostgresExtractionPrompts(db, vacancies)
    return DemandWorkspaces(vacancies, HhVacancyReader(), PostgresDemandStore(db, prompts), prompts)


def build_services(db, files_root, *, master_key_path=None, hh_browser=None):
    connections, vault, provider = build_provider(db, master_key_path)
    connection_writer = PostgresConnectionWriter(db)
    runner_presence = PostgresRunnerReader(db)
    availability = ConnectionAvailability(connections, runner_presence, vault, provider)
    settings = PostgresSettingsReader(db)
    reader = PostgresVersionReader(db)
    workspaces = PostgresWorkspaceReader(db)
    edit_settings = EditSettingsUseCase(workspaces, PostgresWorkspaceWriter(db))
    run_reader = PostgresRunReader(db)
    freeze = FreezeConnectionUseCase(connections)
    run_design, check_design, approve_design, accept_design = design_services(db, freeze, availability, reader)
    prepare_adaptation, refine_adaptation, regenerate_adaptation, adaptation_decisions, adaptation_results = adaptation_services(db, availability)
    commands = PostgresOperationCommands(db, accept_design=accept_design, source_admission=require_reviewed_source,
                                         check_adaptation=adaptation_decisions.check)
    version_writer = PostgresVersionWriter(db)
    resume_queue = ResumeQueue(db)
    collection = PostgresCollectionStore(db)
    vacancies = ClickHouseVacancyReader(collection.sample_card_ids)
    demand = build_demand(db, vacancies)
    follow_up_reader = PostgresFollowUpReader(db)

    def extraction_connection(connection_id):
        connection = collection_connection(connections, connection_id)
        provider.credential_for(connection)
        return connection

    def employer_decision(conn, operation_id, decision):
        PostgresOperationCommands(Transaction(conn)).decide(operation_id, decision)

    follow_up_writer = PostgresFollowUpWriter(partial(execution_transaction, db), persist_operation, employer_decision)
    session_file = os.environ.get("FOUNDARY_HH_SESSION_FILE", "secrets/admin-runtime/hh_session.json")
    browser = hh_browser if hh_browser is not None else HhBrowser(session_file)
    letter_vacancies = HhVacancyReader(HhSignedInVacancyReader(HhCollectionSource(session_file)))
    publication_reader = PostgresPublicationReader(db)
    publication_writer = PostgresPublicationWriter(db)
    return Services(
        follow_up_reader=follow_up_reader,
        start_follow_up=StartFollowUpUseCase(reader, settings, demand, ConnectedStageExecutor(freeze, availability),
                                            follow_up_reader, follow_up_writer, letter_vacancies),
        save_letter=SaveLetterUseCase(follow_up_writer),
        hh_browser=browser,
        publication_reader=publication_reader,
        publication_writer=publication_writer,
        prepare_publication=PreparePublicationUseCase(reader, settings, publication_writer),
        send_publication=SendPublicationUseCase(publication_reader, publication_writer, browser),
        review_publication=ReviewPublicationUseCase(publication_reader, publication_writer, browser),
        resume_import=resume_services(db, files_root, freeze, availability),
        prepare_adaptation_plan=prepare_adaptation,
        refine_adaptation=refine_adaptation,
        regenerate_adaptation=regenerate_adaptation,
        adaptation_results=adaptation_results,
        adaptation_reviews=PostgresAdaptationReviews(db),
        accept_version=AcceptVersionUseCase(settings, version_writer, reader),
        read_versions=ReadVersionsUseCase(reader),
        save_settings=SaveSettingsUseCase(PostgresSettingsWriter(db), validate_settings),
        read_settings=ReadSettingsUseCase(settings),
        edit_settings=edit_settings,
        check_settings=CheckSettingsUseCase(),
        query_settings=QuerySettingsUseCase(workspaces),
        resolve_settings=ResolveSettingsUseCase(workspaces),
        reuse_rule=ReuseRuleUseCase(workspaces, edit_settings),
        read_design=ReadDesignUseCase(PostgresDesignReader(db)),
        start_design=StartDesignUseCase(PostgresDesignSessionWriter(db)),
        save_design_message=SaveDesignMessageUseCase(PostgresDesignMessageWriter(db)),
        run_design=run_design,
        check_design=check_design,
        approve_design=approve_design,
        read_imported_settings=ReadImportedSettingsUseCase(PostgresImportedSettingsReader(db)),
        save_snapshot=SaveSnapshotUseCase(PostgresSnapshotWriter(db), freeze, demand.snapshot),
        save_artifact=SaveArtifactUseCase(PostgresArtifactWriter(db)),
        read_context=ReadContextUseCase(run_reader),
        save_file=SaveFileUseCase(LocalFileWriter(db, files_root)),
        read_file=ReadFileUseCase(LocalFileReader(db, files_root)),
        read_vacancies=ReadVacanciesUseCase(vacancies),
        demand=demand,
        manual_extraction=ManualExtraction(demand, vacancies.extraction_cards, extraction_connection,
                                           PostgresManualExtractionStore(db)),
        vacancy_matches=MatchStore(db),
        vacancy_push=WebPush.from_environment(),
        resume_queue=resume_queue,
        resume_source=employer_source(resume_queue),
        resume_catalog=ResumeCatalog(db),
        collection=collection,
        collection_connection=partial(collection_connection, connections),
        read_unavailable=ReadUnavailableUseCase(run_reader),
        prepare_operation=PrepareOperationUseCase(
            commands, PostgresOperationPreparationReader(db, require_reviewed_source), availability,
        ),
        read_operations=ReadOperationsUseCase(PostgresOperationReader(db)),
        cancel_operation=CancelOperationUseCase(commands),
        retry_operation=RetryOperationUseCase(commands),
        decide_operation=DecideOperationUseCase(commands),
        stage_queue=PostgresStageQueue(db, store_design_result=store_design_result, store_resume_result=store_resume_result,
                                       store_adaptation_result=insert_report),
        deliver_acceptance_events=DeliverAcceptanceEventsUseCase(
            PostgresAcceptanceOutbox(db), AcceptResumeResultUseCase(settings, version_writer, reader),
        ),
        read_connections=ReadConnectionsUseCase(connections, availability),
        edit_connection=EditConnectionUseCase(connections, connection_writer, vault),
        check_connection=CheckConnectionUseCase(connections, connection_writer, availability),
        runner_presence=runner_presence,
        runner_writer=PostgresRunnerWriter(db),
        runner_queue=PostgresStageQueue(db, adapter_type=CODEX, store_design_result=store_design_result,
                                        store_resume_result=store_resume_result, store_adaptation_result=insert_report),
    )
