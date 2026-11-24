"""Локальный HTTP-транспорт: только сценарии приложения и безопасные ошибки."""

from contextlib import asynccontextmanager, suppress
from dataclasses import asdict
import asyncio
import base64
import binascii
import json
import logging
import os
from pathlib import Path
from typing import Literal
from uuid import UUID
from fastapi import FastAPI, Query, Request
from fastapi.responses import JSONResponse, Response, FileResponse
from fastapi.exceptions import RequestValidationError
from pydantic import BaseModel, ConfigDict, Field, SecretStr
from foundary.common import ApplicationError, Audit, canonical, new_id
from foundary.resumes.application.accept import AcceptInput
from foundary.resumes.application.adaptation_inputs import OPERATION_KIND as ADAPTATION_OPERATION
from foundary.resumes.application.read import ReadVersionInput
from foundary.resumes.application.sources import RESUME_SOURCE_KINDS
from foundary.resumes.domain.intake import IMPORT_OPERATIONS
from foundary.settings.application.revisions import SaveSettingsInput, ReadSettingsInput
from foundary.settings.application.workspaces import (
    CheckSettingsInput, EditSettingsInput, ResolveInput, ReuseRuleInput, SettingsQuery,
)
from foundary.settings.domain.design_proposal import OPERATION_KIND as DESIGN_OPERATION
from foundary.runs.application.connections import SaveConnection
from foundary.runtime.design_api import design_routes
from foundary.runtime.adaptation_api import adaptation_routes
from foundary.runtime.demand_api import demand_routes
from foundary.runtime.employer_api import employer_routes
from foundary.runtime.publication_api import publication_routes
from foundary.runtime.resume_api import resume_routes
from foundary.runtime.runner_api import runner_routes
from foundary.runs.application.context import SaveSnapshotInput, SaveArtifactInput, ReadContextInput, ReadUnavailableInput
from foundary.runs.application.execution import (
    DecideOperationInput, Decision, OperationActionInput, PrepareOperationInput, ReadOperationsInput, StageDefinition,
)
from foundary.runs.domain.execution import POLL
from foundary.files.application.artifacts import SaveFileInput, ReadFileInput
from foundary.demand.application.vacancies import VacancyInput
from foundary.employer.domain.follow_up import OPERATION as EMPLOYER_OPERATION


class AuditBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    actor: str = Field(min_length=1, max_length=200)
    reason: str = Field(min_length=1, max_length=2000)


class VersionBody(AuditBody):
    document: dict
    parent_version_id: UUID | None = None


class SettingsBody(AuditBody):
    revision_id: UUID
    definition_id: UUID
    kind: str
    body: dict
    restored_from: UUID | None = None


class WorkspaceBody(AuditBody):
    kind: str
    stage: str
    expected_revision_id: UUID | None
    body: dict


class RestoreWorkspaceBody(AuditBody):
    kind: str
    expected_revision_id: UUID


class CheckWorkspaceBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    definition_id: UUID
    kind: str
    body: dict


class ResolutionBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    profession_id: UUID | None = None
    profile_id: UUID | None = None
    profile: str = "balance"
    policy: str | None = None
    context: dict
    gap: list[str] = Field(default_factory=list, max_length=500)
    one_off: list[dict] = Field(default_factory=list, max_length=256)
    operation_id: UUID | None = None
    semantic_reviews: list[dict] = Field(default_factory=list, max_length=256)


class ReuseRuleBody(AuditBody):
    expected_revision_id: UUID
    operation_id: UUID
    rule: dict


def optional_id(value):
    return str(value) if value is not None else None


class ConnectionBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: str = Field(max_length=140)
    adapter_type: str = Field(max_length=100)
    model: str = Field(max_length=160)
    endpoint: str | None = Field(default=None, max_length=2048)
    expected_revision: UUID | None = None
    new_key: SecretStr | None = Field(default=None, max_length=4096, repr=False)
    clear_key: bool = False


class SnapshotBody(AuditBody):
    snapshot_id: UUID
    operation_id: UUID
    body: dict
    connection_id: UUID | None = None
    demand_snapshot_id: UUID | None = None


class ArtifactBody(AuditBody):
    artifact_id: UUID
    snapshot_id: UUID
    kind: str
    body: dict


class OperationStageBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    kind: str = Field(min_length=1, max_length=100)
    title: str = Field(min_length=1, max_length=180)
    input: dict
    review: Literal["none", "advance", "report", "resume"] = "none"
    approval_required: bool = False


class OperationBody(AuditBody):
    operation_id: UUID
    snapshot_id: UUID
    snapshot_hash: str = Field(pattern=r"^[0-9a-f]{64}$")
    operation_type: str = Field(min_length=1, max_length=100)
    request_id: UUID
    stages: list[OperationStageBody] = Field(min_length=1, max_length=50)


class DecisionBody(AuditBody):
    decision_id: UUID
    stage_id: UUID
    expected_revision: int = Field(ge=0)
    snapshot_hash: str = Field(pattern=r"^[0-9a-f]{64}$")
    target_hash: str = Field(pattern=r"^[0-9a-f]{64}$")
    action: Literal["approve", "accept", "reject"]
    selection: dict = Field(default_factory=dict)


class FileBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    original_name: str
    media_type: str
    content_base64: str = Field(max_length=14 * 1024 * 1024)
    provenance: dict
    version_id: UUID | None = None
    snapshot_id: UUID | None = None


def create_app(services, *, readiness, storage_status, static_dir=None, execution_maintenance=False,
               runner_token_file=None):
    async def maintain_execution():
        while True:
            try:
                await asyncio.to_thread(services.stage_queue.recover_expired)
                await asyncio.to_thread(services.deliver_acceptance_events.execute)
            except ApplicationError as error:
                if error.code != "STORAGE_NOT_ACTIVATED":
                    logging.getLogger("foundary").error("execution_maintenance_failed code=%s", error.code)
            except Exception as error:
                logging.getLogger("foundary").error("execution_maintenance_failed type=%s", type(error).__name__)
            await asyncio.sleep(POLL)

    @asynccontextmanager
    async def lifespan(app):
        # Ошибка миграции не маскируется запуском поверх неполной схемы.
        readiness()
        maintenance = asyncio.create_task(maintain_execution()) if execution_maintenance else None
        try:
            yield
        finally:
            if maintenance:
                maintenance.cancel()
                with suppress(asyncio.CancelledError):
                    await maintenance

    app = FastAPI(title="foundary", lifespan=lifespan, docs_url="/api/docs", redoc_url=None)
    app.include_router(runner_routes(services, runner_token_file))
    app.include_router(design_routes(services))
    app.include_router(resume_routes(services.resume_import))
    app.include_router(demand_routes(services))
    app.include_router(adaptation_routes(services))
    app.include_router(employer_routes(services))
    app.include_router(publication_routes(services))

    @app.exception_handler(ApplicationError)
    async def application_error(request, error):
        return JSONResponse(status_code=error.status, content={"code": error.code, "message": error.message, "details": error.details, "retryable": error.status == 503, "correlation_id": new_id()})

    @app.exception_handler(RequestValidationError)
    async def validation_error(request, error):
        return JSONResponse(status_code=422, content={"code": "INPUT_INVALID", "message": "Проверьте обязательные поля и типы данных.", "details": [{"path": ".".join(map(str, e["loc"])), "reason": e["type"]} for e in error.errors()], "retryable": False, "correlation_id": new_id()})

    @app.exception_handler(Exception)
    async def unexpected_error(request, error):
        correlation_id = new_id()
        logging.getLogger("foundary").error("request_failed correlation_id=%s type=%s", correlation_id, type(error).__name__)
        return JSONResponse(status_code=503, content={"code": "STORAGE_UNAVAILABLE", "message": "Хранилище недоступно. Проверьте локальные сервисы и повторите действие.", "details": [], "retryable": True, "correlation_id": correlation_id})

    @app.get("/health/ready")
    def ready():
        readiness()
        return {"ready": True}

    @app.get("/api/storage")
    def status():
        return storage_status()

    @app.get("/api/history/unavailable")
    def unavailable_history():
        return {"references": json.loads(services.read_unavailable.execute(ReadUnavailableInput()).references_json)}

    @app.get("/api/versions")
    def versions():
        return {"versions": json.loads(services.read_versions.execute(ReadVersionInput()).versions_json)}

    @app.get("/api/versions/{version_id}")
    def version(version_id: UUID):
        return json.loads(services.read_versions.execute(ReadVersionInput(str(version_id))).versions_json)[0]

    @app.post("/api/versions", status_code=201)
    def accept(body: VersionBody):
        return asdict(services.accept_version.execute(AcceptInput(canonical(body.document), body.actor, body.reason, str(body.parent_version_id) if body.parent_version_id else None)))

    @app.post("/api/settings/revisions", status_code=201)
    def save_settings(body: SettingsBody):
        return asdict(services.save_settings.execute(SaveSettingsInput(str(body.revision_id), str(body.definition_id), body.kind, canonical(body.body), body.actor, body.reason, str(body.restored_from) if body.restored_from else None)))

    @app.get("/api/settings/revisions/{revision_id}")
    def settings(revision_id: UUID):
        return json.loads(services.read_settings.execute(ReadSettingsInput(str(revision_id))).content_json)

    @app.get("/api/settings/{definition_id}/history")
    def settings_history(definition_id: UUID):
        return {"revisions": json.loads(services.read_settings.execute(ReadSettingsInput(str(definition_id), True)).content_json)}

    @app.get("/api/settings/imported")
    def imported_settings():
        return json.loads(services.read_imported_settings.execute())

    @app.get("/api/settings/workspaces")
    def workspaces():
        return json.loads(services.query_settings.execute(SettingsQuery()))

    @app.get("/api/settings/workspaces/{definition_id}")
    def workspace(definition_id: UUID):
        return json.loads(services.query_settings.execute(SettingsQuery(str(definition_id))))

    @app.get("/api/settings/workspaces/{definition_id}/history")
    def workspace_history(definition_id: UUID):
        return json.loads(services.query_settings.execute(SettingsQuery(str(definition_id), True)))

    @app.put("/api/settings/workspaces/{definition_id}", status_code=201)
    def edit_workspace(definition_id: UUID, body: WorkspaceBody):
        value = EditSettingsInput(str(definition_id), body.kind, body.stage, optional_id(body.expected_revision_id),
                                  canonical(body.body), body.actor, body.reason)
        return json.loads(services.edit_settings.execute(value))

    @app.post("/api/settings/workspaces/{definition_id}/restore/{revision_id}", status_code=201)
    def restore_workspace(definition_id: UUID, revision_id: UUID, body: RestoreWorkspaceBody):
        value = EditSettingsInput(str(definition_id), body.kind, "active", str(body.expected_revision_id),
                                  "{}", body.actor, body.reason, str(revision_id))
        return json.loads(services.edit_settings.execute(value))

    @app.post("/api/settings/check")
    def check_workspace(body: CheckWorkspaceBody):
        return json.loads(services.check_settings.execute(CheckSettingsInput(str(body.definition_id), body.kind, canonical(body.body))))

    @app.post("/api/settings/resolve")
    def resolve_settings(body: ResolutionBody):
        value = ResolveInput(optional_id(body.profession_id), optional_id(body.profile_id), body.profile, body.policy,
                             canonical(body.context), tuple(body.gap), canonical(body.one_off),
                             optional_id(body.operation_id), canonical(body.semantic_reviews))
        return json.loads(services.resolve_settings.execute(value))

    @app.post("/api/settings/workspaces/{definition_id}/reuse-rule", status_code=201)
    def reuse_rule(definition_id: UUID, body: ReuseRuleBody):
        value = ReuseRuleInput(str(definition_id), str(body.expected_revision_id), str(body.operation_id), canonical(body.rule),
                               body.actor, body.reason)
        return json.loads(services.reuse_rule.execute(value))

    @app.get("/api/connections")
    def connections():
        return services.read_connections.execute()

    def connection_command(body):
        key = body.new_key.get_secret_value() if body.new_key else None
        return SaveConnection(body.name, body.adapter_type, body.model, body.endpoint,
                              optional_id(body.expected_revision), key, body.clear_key)

    @app.post("/api/connections", status_code=201)
    def add_connection(body: ConnectionBody):
        return services.edit_connection.save(new_id(), connection_command(body))

    @app.put("/api/connections/{connection_id}")
    def edit_connection(connection_id: UUID, body: ConnectionBody):
        return services.edit_connection.save(str(connection_id), connection_command(body))

    @app.delete("/api/connections/{connection_id}", status_code=204)
    def delete_connection(connection_id: UUID, expected_revision: UUID):
        services.edit_connection.delete(str(connection_id), str(expected_revision))

    @app.post("/api/connections/{connection_id}/check")
    def check_connection(connection_id: UUID):
        return services.check_connection.execute(str(connection_id))

    @app.post("/api/runs/snapshots", status_code=201)
    def snapshot(body: SnapshotBody):
        if body.body.get("operation_kind") == ADAPTATION_OPERATION:
            raise ApplicationError("OPERATION_INPUT_INVALID", "Подготовьте план в рабочей области адаптации.")
        value = SaveSnapshotInput(str(body.snapshot_id), str(body.operation_id), canonical(body.body),
                                  body.actor, body.reason, optional_id(body.connection_id),
                                  optional_id(body.demand_snapshot_id))
        return asdict(services.save_snapshot.execute(value))

    @app.post("/api/runs/artifacts", status_code=201)
    def artifact(body: ArtifactBody):
        return asdict(services.save_artifact.execute(SaveArtifactInput(str(body.artifact_id), str(body.snapshot_id), body.kind, canonical(body.body), body.actor, body.reason)))

    @app.get("/api/runs/snapshots/{snapshot_id}")
    def context(snapshot_id: UUID):
        return json.loads(services.read_context.execute(ReadContextInput(str(snapshot_id))).context_json)

    def read_operation(operation_id):
        return json.loads(services.read_operations.execute(ReadOperationsInput(str(operation_id))))

    @app.get("/api/operations")
    def operation_list(limit: int = Query(50, ge=1, le=100), offset: int = Query(0, ge=0)):
        return json.loads(services.read_operations.execute(ReadOperationsInput(limit=limit, offset=offset)))

    @app.post("/api/operations", status_code=201)
    def prepare_operation(body: OperationBody):
        legacy_generation = body.operation_type == "adaptation" and any(
            stage.kind == "resume_proposal" or stage.review == "resume" for stage in body.stages
        )
        if body.operation_type == ADAPTATION_OPERATION or legacy_generation:
            raise ApplicationError("OPERATION_INPUT_INVALID", "Подготовьте план в рабочей области адаптации.")
        if body.operation_type == DESIGN_OPERATION:
            raise ApplicationError("OPERATION_INPUT_INVALID", "Начните интервью в сессии разработки направления.")
        if body.operation_type in IMPORT_OPERATIONS:
            raise ApplicationError("OPERATION_INPUT_INVALID", "Начните операцию в рабочей области импорта резюме.")
        if body.operation_type == EMPLOYER_OPERATION:
            raise ApplicationError("OPERATION_INPUT_INVALID", "Начните операцию из принятой версии резюме.")
        stages = tuple(StageDefinition(stage.kind, stage.title, canonical(stage.input), stage.review,
                                       stage.approval_required) for stage in body.stages)
        value = PrepareOperationInput(str(body.operation_id), str(body.snapshot_id), body.snapshot_hash,
                                      body.operation_type, str(body.request_id), body.actor, body.reason, stages)
        return read_operation(services.prepare_operation.execute(value))

    @app.get("/api/operations/{operation_id}")
    def operation_detail(operation_id: UUID):
        return read_operation(operation_id)

    @app.post("/api/operations/{operation_id}/retry")
    def retry_operation(operation_id: UUID, body: AuditBody):
        services.retry_operation.execute(OperationActionInput(str(operation_id), body.actor, body.reason))
        return read_operation(operation_id)

    @app.post("/api/operations/{operation_id}/cancel")
    def cancel_operation(operation_id: UUID, body: AuditBody):
        services.cancel_operation.execute(OperationActionInput(str(operation_id), body.actor, body.reason))
        return read_operation(operation_id)

    @app.post("/api/operations/{operation_id}/decisions")
    def decide_operation(operation_id: UUID, body: DecisionBody):
        decision = Decision(str(body.decision_id), str(body.stage_id), body.expected_revision, body.snapshot_hash,
                            body.target_hash, body.action, Audit(body.actor, body.reason), canonical(body.selection))
        services.decide_operation.execute(DecideOperationInput(str(operation_id), decision))
        return read_operation(operation_id)

    @app.post("/api/files", status_code=201)
    def save_file(body: FileBody):
        kind = body.provenance.get("kind")
        if isinstance(kind, str) and kind in RESUME_SOURCE_KINDS:
            raise ApplicationError("PROVENANCE_INVALID", "Для исходного резюме используйте сценарий импорта.")
        try:
            content = base64.b64decode(body.content_base64, validate=True)
        except (ValueError, binascii.Error):
            raise ApplicationError("FILE_ENCODING_INVALID", "Содержимое файла не является корректным base64.") from None
        return asdict(services.save_file.execute(SaveFileInput(content, body.original_name, body.media_type, canonical(body.provenance), str(body.version_id) if body.version_id else None, str(body.snapshot_id) if body.snapshot_id else None)))

    @app.get("/api/files/{artifact_id}")
    def file(artifact_id: UUID):
        result = services.read_file.execute(ReadFileInput(str(artifact_id)))
        # Original name хранится как метаданные, в заголовок/путь не подставляется.
        return Response(content=result.content, media_type="application/octet-stream", headers={"Content-Disposition": 'attachment; filename="' + str(artifact_id) + '"', "X-Content-Type-Options": "nosniff"})

    @app.get("/api/vacancies")
    def vacancies(limit: int = Query(30, ge=1, le=100)):
        return {"vacancies": json.loads(services.read_vacancies.execute(VacancyInput(limit)).vacancies_json)}

    if static_dir:
        root = Path(static_dir).resolve()

        @app.get("/{path:path}")
        def frontend(path: str):
            target = (root / path).resolve()
            if not target.is_relative_to(root):
                raise ApplicationError("NOT_FOUND", "Страница не найдена.", 404)
            if path.startswith(("api/", "health/")):
                raise ApplicationError("NOT_FOUND", "Метод не найден.", 404)
            response = FileResponse(target if target.is_file() else root / "index.html")
            response.headers["Content-Security-Policy"] = "default-src 'self'; script-src 'self'; style-src 'self'; img-src 'self' data:; connect-src 'self'; object-src 'none'; base-uri 'none'; frame-ancestors 'none'"
            return response
    return app


def application():
    from foundary.runtime.bootstrap import build_services
    from foundary.storage.postgres import Database
    db = Database.from_environment()

    def storage_status():
        with db.connection() as conn:
            runtime = conn.execute("SELECT backend,switched_at FROM admin_runtime WHERE singleton").fetchone()
            count = conn.execute("SELECT count(*) AS n FROM resume_versions").fetchone()["n"]
            unavailable = conn.execute("SELECT count(*) AS n FROM legacy_unavailable_references").fetchone()["n"]
        return {"backend": runtime["backend"], "switched_at": runtime["switched_at"], "versions": count, "demand_source": "clickhouse", "unavailable_references": unavailable}

    return create_app(build_services(db, os.environ.get("FOUNDARY_FILES_DIR", ".local/admin-files")), readiness=lambda: db.ready(os.environ.get("FOUNDARY_MIGRATIONS_DIR", "migrations/admin")), storage_status=storage_status, static_dir=os.environ.get("FOUNDARY_STATIC_DIR"), execution_maintenance=True, runner_token_file=os.environ.get("FOUNDARY_RUNNER_TOKEN_FILE"))
