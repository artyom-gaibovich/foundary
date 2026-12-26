"""Локальный поиск, просмотр версий, выборки и выгрузка резюме."""

from typing import Annotated, Literal
from uuid import UUID

from fastapi import APIRouter
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, ConfigDict, Field, model_validator
from starlette.background import BackgroundTask

from foundary.demand.application.resume_export import make_archive
from foundary.runtime.resume_search import Experience, Text

ResumeId = Annotated[str, Field(pattern=r"^[a-zA-Z0-9_-]{1,100}$")]
Name = Annotated[str, Field(min_length=1, max_length=100, pattern=r"^[^\x00\r\n]+$")]


class Body(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    def json_data(self):
        return self.model_dump(mode="json", exclude_none=True, exclude_unset=True)


class CatalogFilters(Body):
    query: Text = ""
    region: Text = ""
    experience: list[Experience] = Field(default_factory=list, max_length=4)
    work_format: list[Text] = Field(default_factory=list, max_length=5)
    skills: list[Text] = Field(default_factory=list, max_length=50)
    status: list[Text] = Field(default_factory=list, max_length=6)
    salary_from: int | None = Field(None, ge=0, le=10**12)
    salary_to: int | None = Field(None, ge=0, le=10**12)
    only_complete: bool = False
    run_id: UUID | None = None
    job_id: UUID | None = None

    @model_validator(mode="after")
    def check_salary(self):
        if self.salary_from is not None and self.salary_to is not None and self.salary_from > self.salary_to:
            raise ValueError("Неверный диапазон дохода.")
        return self


class Scope(Body):
    filters: CatalogFilters = Field(default_factory=CatalogFilters)
    selection_id: UUID | None = None


class Search(Scope):
    sort: Literal["updated", "collected", "experience", "salary"] = "updated"
    limit: int = Field(25, ge=1, le=100)
    offset: int = Field(0, ge=0, le=2**31 - 1)


class Selection(Body):
    name: Name
    kind: Literal["manual", "dynamic"]
    filters: CatalogFilters | None = None
    ids: list[ResumeId] | None = None


class Edit(Body):
    revision: int = Field(ge=1)
    name: Name | None = None
    filters: CatalogFilters | None = None
    add: list[ResumeId] | None = None
    remove: list[ResumeId] | None = None


class Export(Scope):
    ids: list[ResumeId] | None = None
    markdown: bool = True
    jsonl: bool = True
    include_source: bool = False
    include_incomplete: bool = False

    @model_validator(mode="after")
    def formats(self):
        if not self.markdown and not self.jsonl:
            raise ValueError("Выберите формат.")
        return self


def resume_catalog_routes(services):
    router = APIRouter(prefix="/api/resume-catalog")

    @router.post("/search")
    def search(body: Search):
        return services.resume_catalog.search(body.filters.json_data(), body.selection_id, body.sort, body.limit, body.offset)

    @router.get("/cards/{hh_id}")
    def detail(hh_id: str):
        return services.resume_catalog.detail(hh_id)

    @router.get("/selections")
    def selections():
        return {"selections": services.resume_catalog.selections()}

    @router.post("/selections", status_code=201)
    def create(body: Selection):
        return services.resume_catalog.save_selection(body.json_data())

    @router.patch("/selections/{selection_id}")
    def update(selection_id: UUID, body: Edit):
        return services.resume_catalog.save_selection(body.json_data(), selection_id)

    @router.post("/export/preview")
    def preview(body: Export):
        return services.resume_catalog.preview(body.filters.json_data(), body.selection_id, body.ids)

    @router.post("/export")
    def export(body: Export):
        rows = services.resume_catalog.export_rows(body.filters.json_data(), body.selection_id, body.ids, body.include_incomplete)
        archive = make_archive(rows, with_markdown=body.markdown, with_jsonl=body.jsonl, include_source=body.include_source)
        return StreamingResponse(iter(lambda: archive.read(65536), b""), media_type="application/zip",
                                 headers={"Content-Disposition": 'attachment; filename="resumes.zip"',
                                          "Cache-Control": "no-store"}, background=BackgroundTask(archive.close))

    return router
