"""Локальные маршруты плана, подтверждений и сверки публикации hh."""

import json
from typing import Literal
from uuid import UUID

from fastapi import APIRouter
from pydantic import BaseModel, ConfigDict, Field

from foundary.common import view_json
from foundary.employer.application.publication import PublicationInput


class PlanBody(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    target: str = Field(min_length=24, max_length=80)
    visibility: Literal["preserve", "employers"]
    placement: Literal["review", "about"]


class CurrentPlanBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    fingerprint: str = Field(pattern=r"^[0-9a-f]{64}$")


class ReviewBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    visibility: Literal["employers", "other"]
    title: str | None = Field(default=None, max_length=512)
    about: str | None = Field(default=None, max_length=50_000)


def publication_routes(services):
    router = APIRouter(prefix="/api")

    def view(value):
        return json.loads(view_json(value))

    @router.get("/hh/session")
    def session():
        return services.hh_browser.readiness()

    @router.get("/versions/{version_id}/publications")
    def history(version_id: UUID):
        return view({"history": services.publication_reader.history(str(version_id))})

    @router.post("/versions/{version_id}/publications", status_code=201)
    def prepare(version_id: UUID, body: PlanBody):
        return view(services.prepare_publication.execute(PublicationInput(
            str(version_id), body.target, body.visibility, body.placement,
        )))

    @router.post("/hh/publications/{plan_id}/confirm/{kind}")
    def confirm(plan_id: UUID, kind: Literal["content", "visibility"], body: CurrentPlanBody):
        return view(services.publication_writer.confirm(str(plan_id), body.fingerprint, kind))

    @router.post("/hh/publications/{plan_id}/send")
    def send(plan_id: UUID, body: CurrentPlanBody):
        return view(services.send_publication.execute(str(plan_id), body.fingerprint))

    @router.post("/hh/publications/{plan_id}/cancel")
    def cancel(plan_id: UUID):
        return view(services.publication_writer.cancel(str(plan_id)))

    @router.post("/hh/publications/{plan_id}/review")
    def review(plan_id: UUID, body: ReviewBody):
        observations = body.model_dump(exclude={"visibility"}, exclude_none=True)
        return view(services.review_publication.execute(str(plan_id), body.visibility, observations))

    return router
