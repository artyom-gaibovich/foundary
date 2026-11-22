"""HTTP-контракт выборки, решений оператора и снимка спроса."""

import json
from typing import Literal
from uuid import UUID

from fastapi import APIRouter
from pydantic import BaseModel, ConfigDict, Field, model_validator

from foundary.common import view_json
from foundary.demand.domain.workspace import DemandInput, FrequencyOptions, VacancyFilters

Experience = Literal["noExperience", "between1And3", "between3And6", "moreThan6"]
Source = Literal["key_skills", "requirements", "nice_to_have", "responsibilities", "description"]


class SampleBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    source: Literal["niche", "id", "url", "text"] = "niche"
    value: str = Field(default="", max_length=100_000)
    search_query: str = Field(default="", max_length=500)
    experience: list[Experience] = Field(default_factory=list, max_length=4)
    prompt_id: int | None = Field(default=None, ge=1, le=4294967295)
    limit: int = Field(default=100, ge=1, le=500)
    sources: list[Source] = Field(default_factory=lambda: list(FrequencyOptions().sources), min_length=1, max_length=5)
    min_df: int = Field(default=2, ge=1, le=500)
    min_token_len: int | None = Field(default=None, ge=1, le=40)
    workspace_id: UUID | None = None
    revision: int = Field(default=0, ge=0)

    @model_validator(mode="after")
    def validate_source(self):
        if self.source != "text":
            self.value = self.value.strip()
        if bool(self.workspace_id) != bool(self.revision):
            raise ValueError("Для существующей выборки укажите её редакцию.")
        if "\x00" in self.value or "\x00" in self.search_query:
            raise ValueError("Текст содержит нулевой символ.")
        if self.source == "niche" and self.value:
            raise ValueError("Точечный ввод доступен в режиме одной вакансии.")
        if self.source != "niche" and not self.value.strip():
            raise ValueError("Укажите идентификатор, ссылку или текст вакансии.")
        if self.source in {"id", "url"} and len(self.value) > 2048:
            raise ValueError("Слишком длинный идентификатор или ссылка.")
        return self

    def to_input(self):
        filters = VacancyFilters(
            self.search_query.strip() if self.source == "niche" else "",
            tuple(dict.fromkeys(self.experience)) if self.source == "niche" else (),
            self.prompt_id if self.source in {"niche", "id"} else None,
            self.limit if self.source == "niche" else 1,
        )
        min_token_len = self.min_token_len or (3 if self.source == "niche" else 2)
        frequency = FrequencyOptions(tuple(dict.fromkeys(self.sources)), self.min_df, min_token_len)
        return DemandInput(filters, frequency, self.source, self.value)


class RevisionBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    revision: int = Field(ge=1)


class VacancyChoice(RevisionBody):
    vacancy_key: str = Field(min_length=1, max_length=2048)
    included: bool


class TermChoice(RevisionBody):
    term: str = Field(min_length=1)
    selected: bool


def demand_routes(services):
    router = APIRouter(prefix="/api/demand")

    @router.post("/workspaces/sample")
    def sample(body: SampleBody):
        workspace_id = str(body.workspace_id) if body.workspace_id else None
        return json.loads(view_json(services.demand.sample(body.to_input(), workspace_id, body.revision)))

    @router.get("/workspaces/{workspace_id}")
    def workspace(workspace_id: UUID):
        return json.loads(view_json(services.demand.read(str(workspace_id))))

    @router.put("/workspaces/{workspace_id}/vacancy")
    def vacancy(workspace_id: UUID, body: VacancyChoice):
        result = services.demand.exclude(str(workspace_id), body.revision, body.vacancy_key, body.included)
        return json.loads(view_json(result))

    @router.put("/workspaces/{workspace_id}/term")
    def term(workspace_id: UUID, body: TermChoice):
        result = services.demand.select(str(workspace_id), body.revision, body.term, body.selected)
        return json.loads(view_json(result))

    @router.post("/workspaces/{workspace_id}/snapshot", status_code=201)
    def freeze(workspace_id: UUID, body: RevisionBody):
        return json.loads(view_json(services.demand.freeze(str(workspace_id), body.revision)))

    @router.get("/snapshots/{snapshot_id}")
    def snapshot(snapshot_id: UUID):
        return json.loads(view_json(services.demand.snapshot(str(snapshot_id))))

    return router
