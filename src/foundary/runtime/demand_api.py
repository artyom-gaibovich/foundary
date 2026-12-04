"""HTTP-контракт выборки, решений оператора и снимка спроса."""

import json
from typing import Annotated, Literal
from uuid import UUID

from fastapi import APIRouter, Path, Query, Response
from pydantic import BaseModel, ConfigDict, Field, model_validator

from foundary.common import view_json
from foundary.demand.domain.workspace import MAX_SAMPLE, DemandInput, FrequencyOptions, VacancyFilters

Experience = Literal["noExperience", "between1And3", "between3And6", "moreThan6"]
Source = Literal["key_skills", "requirements", "nice_to_have", "responsibilities", "description"]


class DemandParameters(BaseModel):
    model_config = ConfigDict(extra="forbid")
    search_query: str = Field(default="", max_length=500)
    collection_query: str = Field(default="", max_length=500)
    publication_days: int | None = Field(default=30, ge=1, le=3650)
    unknown_publication: Literal["include", "exclude", "only"] = "include"
    experience: list[Experience] = Field(default_factory=list, max_length=4)
    prompt_id: int | None = Field(default=None, ge=1, le=4294967295)
    limit: int | None = Field(default=100, ge=1, le=MAX_SAMPLE)
    sources: list[Source] = Field(default_factory=lambda: list(FrequencyOptions().sources), min_length=1, max_length=5)
    min_df: int = Field(default=2, ge=1, le=MAX_SAMPLE)
    min_token_len: int | None = Field(default=None, ge=1, le=40)

    @model_validator(mode="after")
    def validate_queries(self):
        if "\x00" in self.search_query or "\x00" in self.collection_query:
            raise ValueError("Поиск содержит нулевой символ.")
        return self

    def to_input(self, source="niche", value="", *, collection_run_id=None):
        niche = source == "niche"
        filters = VacancyFilters(
            search_query=self.search_query.strip() if niche else "",
            experience=tuple(dict.fromkeys(self.experience)) if niche else (),
            prompt_id=self.prompt_id if source in {"niche", "id"} else None,
            limit=self.limit if niche else 1,
            collection_query=self.collection_query if niche else "",
            publication_days=self.publication_days if niche else None,
            unknown_publication=self.unknown_publication if niche else "include",
            collection_run_id=collection_run_id if niche else None,
        )
        min_token_len = self.min_token_len or (3 if niche else 2)
        frequency = FrequencyOptions(tuple(dict.fromkeys(self.sources)), self.min_df, min_token_len)
        return DemandInput(filters, frequency, source, value)


class SampleBody(DemandParameters):
    source: Literal["niche", "id", "url", "text"] = "niche"
    value: str = Field(default="", max_length=100_000)
    collection_run_id: UUID | None = None
    workspace_id: UUID | None = None
    revision: int = Field(default=0, ge=0)

    @model_validator(mode="after")
    def validate_source(self):
        if self.source != "text":
            self.value = self.value.strip()
        if bool(self.workspace_id) != bool(self.revision):
            raise ValueError("Для существующей выборки укажите её редакцию.")
        if "\x00" in self.value:
            raise ValueError("Текст содержит нулевой символ.")
        if self.source == "niche" and self.value:
            raise ValueError("Точечный ввод доступен в режиме одной вакансии.")
        if self.source != "niche" and not self.value.strip():
            raise ValueError("Укажите идентификатор, ссылку или текст вакансии.")
        if self.source in {"id", "url"} and len(self.value) > 2048:
            raise ValueError("Слишком длинный идентификатор или ссылка.")
        return self


class SelectionBody(DemandParameters):
    name: str = Field(min_length=1, max_length=100)
    auto_extract: bool = False


class UpdateSelectionBody(SelectionBody):
    revision: int = Field(ge=1)


class PromptBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: str = Field(min_length=1)
    prompt_text: str = Field(min_length=1)


class UpdatePromptBody(PromptBody):
    revision: str = Field(min_length=1, max_length=64)


class SelectionSampleBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    selection_revision: int = Field(ge=1)
    workspace_revision: int = Field(ge=0)


class RevisionBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    revision: int = Field(ge=1)


class VacancyChoice(RevisionBody):
    vacancy_key: str = Field(min_length=1, max_length=2048)
    included: bool


class VacancyChoices(RevisionBody):
    vacancy_keys: list[Annotated[str, Field(min_length=1, max_length=2048)]] = Field(min_length=1, max_length=MAX_SAMPLE)
    included: bool


class FrequencyExportBody(RevisionBody):
    vacancy_keys: list[Annotated[str, Field(min_length=1, max_length=2048)]] = Field(min_length=1, max_length=MAX_SAMPLE)
    sections: list[Literal["skills", "requirements", "responsibilities", "nice_to_have"]] = Field(
        min_length=1, max_length=4,
    )
    prompt_id: int | None = Field(ge=1, le=4294967295)


class ExtractionStart(RevisionBody):
    run_id: UUID
    vacancy_keys: list[Annotated[str, Field(min_length=1, max_length=10, pattern=r"^[0-9]+$")]] = Field(
        min_length=1, max_length=MAX_SAMPLE,
    )
    prompt_id: int = Field(ge=1, le=4294967295)
    prompt_revision: str | None = Field(default=None, min_length=1, max_length=64)
    connection_id: UUID


class TermChoice(RevisionBody):
    term: str = Field(min_length=1)
    selected: bool


def demand_routes(services):
    router = APIRouter(prefix="/api/demand")

    @router.get("/catalog")
    def catalog():
        return services.demand.catalog()

    @router.get("/extraction-prompts/{prompt_id}")
    def extraction_prompt(prompt_id: Annotated[int, Path(ge=1, le=4294967295)]):
        return services.demand.prompt_detail(prompt_id)

    @router.post("/extraction-prompts", status_code=201)
    def create_prompt(body: PromptBody):
        return services.demand.save_prompt(body.name, body.prompt_text)

    @router.put("/extraction-prompts/{prompt_id}")
    def update_prompt(prompt_id: Annotated[int, Path(ge=1, le=4294967295)], body: UpdatePromptBody):
        return services.demand.save_prompt(body.name, body.prompt_text, prompt_id, body.revision)

    @router.delete("/extraction-prompts/{prompt_id}", status_code=204)
    def delete_prompt(prompt_id: Annotated[int, Path(ge=1, le=4294967295)],
                      revision: Annotated[str | None, Query(min_length=1, max_length=64)] = None):
        services.demand.delete_prompt(prompt_id, revision)

    @router.get("/selections")
    def selections():
        return json.loads(view_json({"selections": services.demand.selections()}))

    @router.get("/selections/{selection_id}")
    def selection(selection_id: UUID):
        return json.loads(view_json(services.demand.selection(str(selection_id))))

    @router.post("/selections", status_code=201)
    def create_selection(body: SelectionBody):
        return json.loads(view_json(services.demand.save_selection(body.name, body.to_input(), auto_extract=body.auto_extract)))

    @router.put("/selections/{selection_id}")
    def update_selection(selection_id: UUID, body: UpdateSelectionBody):
        result = services.demand.save_selection(body.name, body.to_input(), str(selection_id), body.revision,
                                                auto_extract=body.auto_extract)
        return json.loads(view_json(result))

    @router.post("/selections/{selection_id}/sample")
    def sample_selection(selection_id: UUID, body: SelectionSampleBody):
        result = services.demand.sample_selection(str(selection_id), body.selection_revision, body.workspace_revision)
        return json.loads(view_json(result))

    @router.post("/workspaces/sample")
    def sample(body: SampleBody):
        workspace_id = str(body.workspace_id) if body.workspace_id else None
        value = body.to_input(body.source, body.value,
                              collection_run_id=str(body.collection_run_id) if body.collection_run_id else None)
        return json.loads(view_json(services.demand.sample(value, workspace_id, body.revision)))

    @router.get("/workspaces/{workspace_id}")
    def workspace(workspace_id: UUID):
        return json.loads(view_json(services.demand.read(str(workspace_id))))

    @router.put("/workspaces/{workspace_id}/vacancy")
    def vacancy(workspace_id: UUID, body: VacancyChoice):
        result = services.demand.exclude(str(workspace_id), body.revision, body.vacancy_key, body.included)
        return json.loads(view_json(result))

    @router.put("/workspaces/{workspace_id}/vacancies")
    def vacancies(workspace_id: UUID, body: VacancyChoices):
        result = services.demand.set_vacancy_participation(
            str(workspace_id), body.revision, body.vacancy_keys, body.included,
        )
        return json.loads(view_json(result))

    @router.post("/workspaces/{workspace_id}/frequency-export/preview")
    def preview_frequency_export(workspace_id: UUID, body: FrequencyExportBody):
        return services.demand.preview_frequency_export(
            str(workspace_id), body.revision, body.vacancy_keys, body.sections, body.prompt_id,
        )

    @router.post("/workspaces/{workspace_id}/frequency-export", response_class=Response)
    def export_frequency(workspace_id: UUID, body: FrequencyExportBody):
        filename, archive = services.demand.export_frequency(
            str(workspace_id), body.revision, body.vacancy_keys, body.sections, body.prompt_id,
        )
        return Response(archive, media_type="application/zip", headers={
            "Content-Disposition": f'attachment; filename="{filename}"',
        })

    @router.put("/workspaces/{workspace_id}/term")
    def term(workspace_id: UUID, body: TermChoice):
        result = services.demand.select(str(workspace_id), body.revision, body.term, body.selected)
        return json.loads(view_json(result))

    @router.post("/workspaces/{workspace_id}/extractions", status_code=202)
    def start_extraction(workspace_id: UUID, body: ExtractionStart):
        return services.manual_extraction.start(
            str(workspace_id), body.revision, body.vacancy_keys, body.prompt_id, str(body.connection_id), str(body.run_id),
            prompt_revision=body.prompt_revision,
        )

    @router.get("/workspaces/{workspace_id}/extractions")
    def extraction_runs(workspace_id: UUID, limit: int = Query(20, ge=1, le=100), offset: int = Query(0, ge=0)):
        return {"runs": services.manual_extraction.runs(str(workspace_id), limit, offset)}

    @router.get("/workspaces/{workspace_id}/extractions/{run_id}")
    def extraction_run(workspace_id: UUID, run_id: UUID):
        return services.manual_extraction.run(str(workspace_id), str(run_id))

    @router.post("/workspaces/{workspace_id}/extractions/{run_id}/retry", status_code=202)
    def retry_extraction(workspace_id: UUID, run_id: UUID):
        return services.manual_extraction.retry(str(workspace_id), str(run_id))

    @router.post("/workspaces/{workspace_id}/snapshot", status_code=201)
    def freeze(workspace_id: UUID, body: RevisionBody):
        return json.loads(view_json(services.demand.freeze(str(workspace_id), body.revision)))

    @router.get("/workspaces/{workspace_id}/snapshots")
    def snapshots(workspace_id: UUID):
        return json.loads(view_json({"snapshots": services.demand.snapshots(str(workspace_id))}))

    @router.get("/snapshots/{snapshot_id}")
    def snapshot(snapshot_id: UUID):
        return json.loads(view_json(services.demand.snapshot(str(snapshot_id))))

    return router
