"""HTTP-контракт управляемой адаптации резюме."""

import json
from typing import Annotated, Literal
from uuid import UUID

from fastapi import APIRouter
from pydantic import BaseModel, ConfigDict, Field

from foundary.common import ApplicationError, canonical, view_json
from foundary.resumes.application.adaptation import PrepareAdaptationPlan, with_job_titles
from foundary.resumes.application.adaptation_inputs import AdaptationSelection
from foundary.resumes.application.adaptation_refinement import RefineInput, RegenerateInput
from foundary.resumes.domain.adaptation_plan import OPERATION_KIND
from foundary.runs.application.execution import ReadOperationsInput


class EvidenceBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    term: str = Field(min_length=1, max_length=500)
    entity_id: UUID
    field: str = Field(min_length=1, max_length=100)
    reason: str = Field(min_length=1, max_length=2000)


class AdaptationBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    source_version_id: UUID
    demand_snapshot_id: UUID
    connection_id: UUID
    profile: Literal["monster", "techie", "balance"] = "balance"
    profile_id: UUID | None = None
    policy: Literal["honest", "augment", "overreach"] | None = None
    role: str | None = Field(default=None, max_length=200)
    grade: str | None = Field(default=None, max_length=200)
    specialization: str | None = Field(default=None, max_length=200)
    platform: str | None = Field(default=None, max_length=200)
    one_off: list[dict] = Field(default_factory=list, max_length=256)
    semantic_reviews: list[dict] = Field(default_factory=list, max_length=256)
    evidence: list[EvidenceBody] = Field(default_factory=list, max_length=500)
    reason: str = Field(default="Подготовка плана адаптации", min_length=1, max_length=1000)

    def command(self):
        return PrepareAdaptationPlan(AdaptationSelection(
            str(self.source_version_id), str(self.demand_snapshot_id), str(self.connection_id), self.profile,
            str(self.profile_id) if self.profile_id else None, self.policy, self.role, self.grade,
            self.specialization, self.platform, canonical(self.one_off), canonical(self.semantic_reviews),
            canonical([item.model_dump(mode="json") for item in self.evidence]),
        ), self.reason)


class HumanReviewBody(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    result_id: UUID
    expected_revision: int = Field(ge=1)
    status: Literal["pass", "weak", "fail"]
    reason: str = Field(min_length=1, max_length=2000)


class RegenerateBody(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    expected_revision: int = Field(ge=1)
    reason: str = Field(min_length=1, max_length=2000)


class RefineBody(RegenerateBody):
    entity_id: UUID
    field: str = Field(min_length=1, max_length=100)
    method: Literal["manual", "agent"]
    value: str | list[str] | None = None


class JobTitlesBody(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    expected_revision: int = Field(ge=1)
    titles: dict[UUID, Annotated[str, Field(min_length=1, max_length=200)]] = Field(max_length=50)


def adaptation_routes(services):
    router = APIRouter(prefix="/api/adaptations")

    def read_operation(operation_id):
        return json.loads(services.read_operations.execute(ReadOperationsInput(operation_id)))

    @router.get("/inputs")
    def options(demand_id: UUID | None = None):
        return json.loads(view_json(services.adaptation_results.options(str(demand_id) if demand_id else None)))

    @router.post("/plans", status_code=201)
    def prepare(body: AdaptationBody):
        return read_operation(services.prepare_adaptation_plan.execute(body.command()))

    @router.post("/{operation_id}/job-titles", status_code=201)
    def job_titles(operation_id: UUID, body: JobTitlesBody):
        operation = read_operation(str(operation_id))
        if (operation["operation_type"] != OPERATION_KIND or "approve" not in operation["actions"]
                or operation["revision"] != body.expected_revision):
            raise ApplicationError("REVISION_CONFLICT", "Откройте план, который ожидает подтверждения.", 409)
        base = services.adaptation_results.base(str(operation_id), body.expected_revision)
        plan = base["plan"]
        if plan["mode"] != "point" or plan["policy"] != "overreach" or plan.get("refinement"):
            raise ApplicationError("ADAPTATION_TITLE_POLICY", "Выберите Overreach для адаптации под одну вакансию.")
        selection = AdaptationSelection(**base["snapshot"]["adaptation"]["selection"])
        selection = with_job_titles(selection, {str(identity): title for identity, title in body.titles.items()})
        command = PrepareAdaptationPlan(selection, "Уточнение формулировок должностей в режиме Overreach")
        return read_operation(services.prepare_adaptation_plan.execute(command))

    @router.get("/{operation_id}/review")
    def review(operation_id: UUID):
        return json.loads(view_json(services.adaptation_reviews.read(str(operation_id))))

    @router.post("/{operation_id}/review", status_code=201)
    def confirm(operation_id: UUID, body: HumanReviewBody):
        return services.adaptation_reviews.confirm(str(operation_id), str(body.result_id), body.expected_revision,
                                                   body.status, body.reason)

    @router.post("/{operation_id}/refinements", status_code=201)
    def refine(operation_id: UUID, body: RefineBody):
        value = tuple(body.value) if isinstance(body.value, list) else body.value
        command = RefineInput(str(operation_id), body.expected_revision, str(body.entity_id), body.field,
                              body.method, body.reason, value)
        return read_operation(services.refine_adaptation.execute(command))

    @router.post("/{operation_id}/regenerations", status_code=201)
    def regenerate(operation_id: UUID, body: RegenerateBody):
        return read_operation(services.regenerate_adaptation.execute(
            RegenerateInput(str(operation_id), body.expected_revision, body.reason),
        ))

    return router
