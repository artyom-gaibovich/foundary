"""Маршруты подписок, ленты вакансий и уведомлений устройств."""

from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Query
from pydantic import BaseModel, ConfigDict, Field, StringConstraints

from foundary.common import ApplicationError
from foundary.resumes.application.read import ReadVersionInput
from foundary.demand.infrastructure.web_push import validate_device

HhId = Annotated[str, StringConstraints(pattern=r"^[0-9]{1,20}$")]
Term = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=80)]


class SubscriptionBody(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    version_id: UUID
    selection_id: UUID
    connection_id: UUID
    name: str = Field(min_length=1, max_length=100)
    goal: str = Field(min_length=1, max_length=500)
    required_terms: list[Term] = Field(default_factory=list, max_length=20)
    enabled: bool = True
    revision: int = Field(default=0, ge=0)


class PushKeys(BaseModel):
    auth: str = Field(max_length=32)
    p256dh: str = Field(max_length=100)


class PushDevice(BaseModel):
    endpoint: str = Field(max_length=2048)
    keys: PushKeys


def match_routes(services):
    router = APIRouter(prefix="/api")

    def save(body, identity=None):
        if any("\x00" in text for text in (body.name, body.goal, *body.required_terms)):
            raise ApplicationError("VACANCY_SUBSCRIPTION_INVALID", "Проверьте текст подписки.")
        services.read_versions.execute(ReadVersionInput(str(body.version_id)))
        services.demand.selection(str(body.selection_id))
        services.collection_connection(str(body.connection_id))
        return services.vacancy_matches.save(body.model_dump(), identity)

    @router.get("/vacancy-match-subscriptions")
    def subscriptions(selection_id: UUID | None = None):
        return {"subscriptions": services.vacancy_matches.subscriptions(selection_id=selection_id)}

    @router.post("/vacancy-match-subscriptions", status_code=201)
    def create(body: SubscriptionBody):
        return save(body)

    @router.put("/vacancy-match-subscriptions/{identity}")
    def update(identity: UUID, body: SubscriptionBody):
        return save(body, identity)

    @router.delete("/vacancy-match-subscriptions/{identity}")
    def delete(identity: UUID, revision: int = Query(ge=1)):
        services.vacancy_matches.delete(identity, revision)
        return {"deleted": True}

    @router.get("/vacancy-matches")
    def matches(offset: int = Query(default=0, ge=0)):
        return {"matches": services.vacancy_matches.feed(offset=offset)}

    @router.get("/vacancy-matches/{hh_id}")
    def detail(hh_id: HhId):
        rows = services.vacancy_matches.feed(hh_id)
        if not rows:
            raise ApplicationError("VACANCY_MATCH_NOT_FOUND", "Совпадение не найдено.", 404)
        return rows[0]

    @router.post("/vacancy-matches/{hh_id}/skip")
    def skip(hh_id: HhId):
        detail(hh_id)
        services.vacancy_matches.skip(hh_id)
        return {"skipped": True}

    @router.get("/vacancy-push")
    def configuration():
        return {"public_key": services.vacancy_push.public_key}

    @router.post("/vacancy-push/devices", status_code=201)
    def register(body: PushDevice):
        if not services.vacancy_push.public_key:
            raise ApplicationError("VACANCY_PUSH_UNCONFIGURED", "Настройте Web Push на сервере.", 503)
        keys = body.keys.model_dump()
        validate_device(body.endpoint, keys)
        return {"id": services.vacancy_matches.register(body.endpoint, keys)}

    @router.delete("/vacancy-push/devices/{identity}")
    def unregister(identity: UUID):
        services.vacancy_matches.unregister(identity)
        return {"enabled": False}

    @router.post("/vacancy-push/devices/{identity}/test")
    def test_push(identity: UUID):
        device = services.vacancy_matches.device(identity)
        if not device:
            raise ApplicationError("VACANCY_PUSH_DEVICE_NOT_FOUND", "Включите уведомления на этом устройстве.", 404)
        services.vacancy_push.send(device)
        return {"accepted": True}

    return router
