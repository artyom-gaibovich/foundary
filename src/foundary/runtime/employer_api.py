"""HTTP-контракт работы с работодателем в контексте принятого резюме."""

import json
from dataclasses import asdict
from typing import Literal
from uuid import UUID

from fastapi import APIRouter
from pydantic import BaseModel, ConfigDict, Field

from foundary.common import ApplicationError, view_json
from foundary.employer.application.follow_up import FollowUpInput, LetterInput, LetterVacancy
from foundary.employer.domain.follow_up import COVER, MAX_LETTER, MAX_MESSAGE
from foundary.runs.domain.execution import ERROR_MESSAGES


class FollowUpBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    request_id: UUID
    demand_id: UUID
    vacancy_key: str = Field(min_length=1, max_length=2048)
    connection_id: UUID
    kind: Literal["cover_letter", "rejection_analysis"]
    message: str | None = Field(default=None, max_length=MAX_MESSAGE)


class LetterBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    result_id: UUID
    expected_revision: int = Field(ge=0)
    text: str = Field(min_length=1, max_length=MAX_LETTER)


class VacancyLinkBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    url: str = Field(min_length=1, max_length=2048)


class LetterVacancyBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    source: Literal["url", "text"]
    description: str = Field(min_length=1, max_length=1_048_576)
    url: str | None = Field(default=None, max_length=2048)
    title: str | None = Field(default=None, max_length=2048)
    employer: str | None = Field(default=None, max_length=2048)
    key_skills: str | None = Field(default=None, max_length=1_048_576)
    experience: str | None = Field(default=None, max_length=128)


class QuickLetterBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    request_id: UUID
    connection_id: UUID
    vacancy: LetterVacancyBody


def entry_view(row):
    return {**row, "error_message": ERROR_MESSAGES.get(row["error_code"])}


def employer_routes(services):
    router = APIRouter(prefix="/api")

    @router.get("/employer/vacancies")
    def vacancies():
        return json.loads(view_json({"snapshots": services.follow_up_reader.options()}))

    @router.get("/versions/{version_id}/employer")
    def history(version_id: UUID):
        rows = services.follow_up_reader.history(str(version_id))
        return json.loads(view_json({"history": [entry_view(row) for row in rows]}))

    @router.post("/employer/cover-letter/preview")
    def preview_vacancy(body: VacancyLinkBody):
        return {"vacancy": asdict(services.start_follow_up.preview(body.url))}

    @router.post("/versions/{version_id}/employer/cover-letter", status_code=201)
    def quick_letter(version_id: UUID, body: QuickLetterBody):
        operation = services.start_follow_up.quick_letter(
            str(body.request_id), str(version_id), str(body.connection_id), LetterVacancy(**body.vacancy.model_dump()),
        )
        return {"operation_id": operation}

    @router.get("/employer/cover-letter/{operation_id}")
    def letter(operation_id: UUID):
        row = services.follow_up_reader.entry(str(operation_id))
        if row is None or row["kind"] != COVER:
            raise ApplicationError("LETTER_NOT_FOUND", "Сопроводительное письмо не найдено.", 404)
        return json.loads(view_json(entry_view(row)))

    @router.post("/versions/{version_id}/employer", status_code=201)
    def prepare(version_id: UUID, body: FollowUpBody):
        operation = services.start_follow_up.execute(FollowUpInput(
            str(body.request_id), str(version_id), str(body.demand_id), body.vacancy_key,
            str(body.connection_id), body.kind, body.message,
        ))
        return {"operation_id": operation}

    @router.put("/employer/{operation_id}/letter")
    def save_letter(operation_id: UUID, body: LetterBody):
        revision = services.save_letter.execute(LetterInput(
            str(operation_id), str(body.result_id), body.expected_revision, body.text,
        ))
        return {"revision": revision}

    return router
