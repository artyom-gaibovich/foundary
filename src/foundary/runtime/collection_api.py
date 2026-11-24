"""Маршруты заданий, запусков и перехода к расчёту спроса."""

from datetime import time
from typing import Annotated, Literal
from uuid import UUID

from fastapi import APIRouter, Query
from pydantic import BaseModel, ConfigDict, Field, StringConstraints, model_validator

from foundary.common import ApplicationError
from foundary.demand.domain.collection import schedule_zone
from foundary.demand.domain.workspace import DemandInput, FrequencyOptions, VacancyFilters
from foundary.runtime.demand_api import Experience


class SearchSettings(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    query: str = Field(min_length=1, max_length=500, pattern=r"^[^\x00\r\n]+$")
    area: str = Field(default="", pattern=r"^[0-9]{0,10}$")
    experience: Experience | Literal[""] = ""
    period_days: int = Field(default=30, ge=1, le=30)
    selection_ids: list[UUID] = Field(default_factory=list, max_length=20)
    connection_id: UUID | None = None

    @model_validator(mode="after")
    def validate_directions(self):
        if self.selection_ids and not self.connection_id:
            raise ValueError("Выберите подключение модели для извлечения.")
        self.selection_ids = list(dict.fromkeys(self.selection_ids))
        return self


LocalTime = Annotated[str, StringConstraints(pattern=r"^([01][0-9]|2[0-3]):[0-5][0-9]$")]


class JobBody(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    name: str = Field(min_length=1, max_length=100, pattern=r"^[^\x00\r\n]+$")
    settings: SearchSettings
    local_time: LocalTime = "09:00"
    timezone: str = Field(default="Europe/Moscow", min_length=1, max_length=100)
    enabled: bool = False
    revision: int = Field(default=0, ge=0)


def collection_routes(services):
    router = APIRouter(prefix="/api/vacancy-collection")

    @router.get("/jobs")
    def jobs():
        return {"jobs": services.collection.jobs()}

    def validate_settings(settings):
        if settings.selection_ids:
            selected = {str(item["selection_id"]) for item in services.demand.selections()}
            if any(str(selection_id) not in selected for selection_id in settings.selection_ids):
                raise ApplicationError("DEMAND_SELECTION_NOT_FOUND", "Настройки отбора не найдены.", 404)
            services.collection_connection(str(settings.connection_id))
        return settings.model_dump(mode="json")

    def save(body, job_id=None):
        schedule_zone(body.timezone)
        return services.collection.save_job(body.name, validate_settings(body.settings), time.fromisoformat(body.local_time),
                              body.timezone, body.enabled, job_id=job_id, revision=body.revision)

    @router.post("/jobs", status_code=201)
    def create(body: JobBody):
        return save(body)

    @router.put("/jobs/{job_id}")
    def update(job_id: UUID, body: JobBody):
        return save(body, job_id)

    @router.post("/jobs/{job_id}/run", status_code=202)
    def run_job(job_id: UUID):
        return services.collection.enqueue(job_id=job_id)

    @router.post("/runs", status_code=202)
    def run_once(body: SearchSettings):
        return services.collection.enqueue(settings=validate_settings(body))

    @router.get("/runs")
    def runs(limit: int = Query(50, ge=1, le=100), offset: int = Query(0, ge=0)):
        return {"runs": services.collection.runs(limit=limit, offset=offset)}

    @router.get("/runs/{run_id}")
    def run(run_id: UUID):
        return services.collection.run(run_id)

    @router.post("/runs/{run_id}/retry", status_code=202)
    def retry(run_id: UUID):
        return services.collection.retry(run_id)

    @router.post("/runs/{run_id}/sample", status_code=201)
    def sample(run_id: UUID):
        value = DemandInput(
            VacancyFilters(publication_days=None, collection_run_id=str(run_id)),
            FrequencyOptions(sources=("key_skills", "description")),
        )
        return services.demand.sample(value)

    return router
