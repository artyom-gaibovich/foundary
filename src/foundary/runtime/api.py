"""Локальный HTTP-транспорт: только сценарии приложения и безопасные ошибки."""

from contextlib import asynccontextmanager
from dataclasses import asdict
import base64
import binascii
import json
import logging
import os
from pathlib import Path
from uuid import UUID
from fastapi import FastAPI, Query, Request
from fastapi.responses import JSONResponse, Response, FileResponse
from fastapi.exceptions import RequestValidationError
from pydantic import BaseModel, ConfigDict, Field
from foundary.common import ApplicationError, canonical, new_id
from foundary.resumes.application.accept import AcceptInput
from foundary.resumes.application.read import ReadVersionInput
from foundary.settings.application.revisions import SaveSettingsInput, ReadSettingsInput
from foundary.settings.application.workspaces import (
    CheckSettingsInput, EditSettingsInput, ResolveInput, ReuseRuleInput, SettingsQuery,
)
from foundary.runs.application.context import SaveSnapshotInput, SaveArtifactInput, ReadContextInput, ReadUnavailableInput
from foundary.files.application.artifacts import SaveFileInput, ReadFileInput
from foundary.demand.application.vacancies import VacancyInput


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


class SnapshotBody(AuditBody):
    snapshot_id: UUID
    operation_id: UUID
    body: dict


class ArtifactBody(AuditBody):
    artifact_id: UUID
    snapshot_id: UUID
    kind: str
    body: dict


class FileBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    original_name: str
    media_type: str
    content_base64: str = Field(max_length=14 * 1024 * 1024)
    provenance: dict
    version_id: UUID | None = None
    snapshot_id: UUID | None = None


def create_app(services, *, readiness, storage_status, static_dir=None):
    @asynccontextmanager
    async def lifespan(app):
        # Ошибка миграции не маскируется запуском поверх неполной схемы.
        readiness()
        yield

    app = FastAPI(title="foundary", lifespan=lifespan, docs_url="/api/docs", redoc_url=None)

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

    @app.post("/api/runs/snapshots", status_code=201)
    def snapshot(body: SnapshotBody):
        return asdict(services.save_snapshot.execute(SaveSnapshotInput(str(body.snapshot_id), str(body.operation_id), canonical(body.body), body.actor, body.reason)))

    @app.post("/api/runs/artifacts", status_code=201)
    def artifact(body: ArtifactBody):
        return asdict(services.save_artifact.execute(SaveArtifactInput(str(body.artifact_id), str(body.snapshot_id), body.kind, canonical(body.body), body.actor, body.reason)))

    @app.get("/api/runs/snapshots/{snapshot_id}")
    def context(snapshot_id: UUID):
        return json.loads(services.read_context.execute(ReadContextInput(str(snapshot_id))).context_json)

    @app.post("/api/files", status_code=201)
    def save_file(body: FileBody):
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

    return create_app(build_services(db, os.environ.get("FOUNDARY_FILES_DIR", ".local/admin-files")), readiness=lambda: db.ready(os.environ.get("FOUNDARY_MIGRATIONS_DIR", "migrations/admin")), storage_status=storage_status, static_dir=os.environ.get("FOUNDARY_STATIC_DIR"))
