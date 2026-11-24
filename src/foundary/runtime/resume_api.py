"""HTTP-операции импорта и чтения источников резюме."""

import base64
import binascii
import json
from uuid import UUID

from fastapi import APIRouter, Request
from pydantic import BaseModel, ConfigDict, Field, ValidationError
from starlette.concurrency import run_in_threadpool

from foundary.common import ApplicationError, view_json
from foundary.resumes.application.extraction import MAX_FILE_BYTES, MAX_TEXT_LENGTH
from foundary.resumes.application.parse import ParseResumeInput
from foundary.resumes.application.review import (
    AcceptResumeInput, RecordHumanReviewInput, ReviewResumeInput, ReviseResumeInput,
)
from foundary.resumes.application.sources import ImportSourceInput
from foundary.runtime.resume_export_api import export_routes

MAX_UPLOAD_REQUEST = 4 * ((MAX_FILE_BYTES + 2) // 3) + 4096


class SourceBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    content_base64: str
    original_name: str = Field(min_length=1, max_length=512)
    media_type: str = Field(max_length=200)
    candidate_label: str = Field(min_length=1, max_length=200)
    target: str = Field(default="", max_length=200)
    candidate_id: UUID | None = None


class TextBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    text: str = Field(max_length=MAX_TEXT_LENGTH)
    candidate_label: str = Field(default="", max_length=200)
    target: str = Field(default="", max_length=200)
    candidate_id: UUID | None = None
    source_id: UUID | None = None


class ParseBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    profession_id: UUID
    structure_revision_id: UUID
    connection_id: UUID
    request_id: UUID
    review_draft_id: UUID | None = None


class RevisionBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    sections: dict
    entities: list[dict] = Field(max_length=5000)
    clarified_questions: list[str] = Field(default_factory=list, max_length=100)
    candidate_confirmation: str | None = Field(default=None, min_length=1, max_length=2000)


class ReviewBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    connection_id: UUID
    request_id: UUID


class HumanReviewBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    report_id: UUID
    scores: list[dict] = Field(max_length=500)
    findings: list[dict] = Field(max_length=500)


class AcceptBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    decision_id: UUID
    review_hash: str = Field(pattern=r"^[0-9a-f]{64}$")
    acknowledge_weak: bool = False
    reason: str = Field(min_length=1, max_length=2000)


async def read_upload(request, schema, limit):
    raw = bytearray()
    async for chunk in request.stream():
        if len(raw) + len(chunk) > limit:
            raise ApplicationError("FILE_TOO_LARGE", "Размер исходного материала превышает допустимый предел.", 413)
        raw.extend(chunk)
    try:
        return schema.model_validate_json(raw)
    except ValidationError:
        raise ApplicationError("SOURCE_INVALID", "Проверьте поля исходного материала и допустимую длину текста.") from None


def view(value):
    return json.loads(view_json(value))


def import_routes(services):
    routes = APIRouter(prefix="/api/resume-imports")

    def import_and_extract(value):
        source_id = services.import_source.execute(value)
        return view(services.extract_source.execute(source_id))

    @routes.get("")
    def list_sources():
        return {"sources": view(services.sources.list())}

    @routes.post("", status_code=201)
    async def upload_file(request: Request):
        body = await read_upload(request, SourceBody, MAX_UPLOAD_REQUEST)
        try:
            content = base64.b64decode(body.content_base64, validate=True)
        except (ValueError, binascii.Error):
            raise ApplicationError("FILE_ENCODING_INVALID", "Не удалось прочитать содержимое файла.") from None
        return await run_in_threadpool(import_and_extract, ImportSourceInput(
            content, body.original_name, body.media_type, body.candidate_label, body.target,
            str(body.candidate_id) if body.candidate_id else None,
        ))

    @routes.post("/text", status_code=201)
    async def paste_text(request: Request):
        body = await read_upload(request, TextBody, MAX_TEXT_LENGTH * 12 + 4096)
        return await run_in_threadpool(import_and_extract, ImportSourceInput(
            body.text.encode("utf-8"), "Вставленный текст.txt", "text/plain", body.candidate_label, body.target,
            str(body.candidate_id) if body.candidate_id else None, str(body.source_id) if body.source_id else None, True,
        ))

    @routes.get("/{source_id}")
    def get_source(source_id: UUID):
        source = services.sources.get(str(source_id))
        return view({**source, "operations": services.intake.source_runs(str(source_id))})

    @routes.post("/{source_id}/extract")
    def extract_source(source_id: UUID):
        return view(services.extract_source.execute(str(source_id)))

    @routes.post("/{source_id}/parse", status_code=201)
    def parse(source_id: UUID, body: ParseBody):
        operation_id = services.parse.execute(ParseResumeInput(
            str(source_id), str(body.profession_id), str(body.structure_revision_id),
            str(body.connection_id), str(body.request_id),
            str(body.review_draft_id) if body.review_draft_id else None,
        ))
        return {"operation_id": operation_id}

    @routes.get("/drafts/{draft_id}")
    def draft(draft_id: UUID):
        return view(services.intake.draft(str(draft_id)))

    @routes.post("/drafts/{draft_id}/revisions", status_code=201)
    async def revise(draft_id: UUID, request: Request):
        body = await read_upload(request, RevisionBody, 2 * 1024 * 1024 + 8192)
        value = ReviseResumeInput(str(draft_id), body.sections, tuple(body.entities), tuple(body.clarified_questions),
                                  body.candidate_confirmation)
        revision = await run_in_threadpool(services.revise.execute, value)
        return {"draft_id": revision}

    @routes.post("/drafts/{draft_id}/reviews", status_code=201)
    def review(draft_id: UUID, body: ReviewBody):
        operation_id = services.review.execute(ReviewResumeInput(str(draft_id), str(body.connection_id), str(body.request_id)))
        return {"operation_id": operation_id}

    @routes.post("/drafts/{draft_id}/human-review", status_code=201)
    def human_review(draft_id: UUID, body: HumanReviewBody):
        report_id = services.record_human.execute(RecordHumanReviewInput(
            str(draft_id), str(body.report_id), tuple(body.scores), tuple(body.findings),
        ))
        return {"report_id": report_id}

    @routes.post("/drafts/{draft_id}/accept", status_code=201)
    def accept(draft_id: UUID, body: AcceptBody):
        version_id = services.accept.execute(AcceptResumeInput(
            str(draft_id), str(body.decision_id), body.review_hash, body.acknowledge_weak, body.reason,
        ))
        return {"version_id": version_id}

    return routes


def resume_routes(services):
    routes = APIRouter()
    routes.include_router(import_routes(services))
    routes.include_router(export_routes(services.exports))
    return routes
