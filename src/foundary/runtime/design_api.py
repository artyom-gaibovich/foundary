"""HTTP-маршруты разработки профессионального направления."""

from uuid import UUID

from fastapi import APIRouter
from pydantic import BaseModel, ConfigDict, Field

from foundary.common import canonical, new_id
from foundary.settings.application.design_interview import RunDesignInput
from foundary.settings.application.design_proposal import ApproveDesignInput, CheckDesignInput
from foundary.settings.application.design_session import ReadDesignInput, SaveDesignMessageInput, StartDesignInput


class StartDesignBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    title: str = Field(min_length=1, max_length=200)
    definition_id: UUID | None = None


class SaveMessageBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    message_id: UUID
    text: str = Field(min_length=1, max_length=20000)


class RunMessageBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    connection_id: UUID
    expected_revision_id: UUID | None
    source_version_id: UUID | None = None


class CheckDesignBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    operation_id: UUID | None = None
    semantic_reviews: list[dict] = Field(default_factory=list, max_length=256)
    restored_from: UUID | None = None


class ApproveDesignBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    expected_revision_id: UUID
    reason: str = Field(min_length=1, max_length=2000)
    semantic_reviews: list[dict] = Field(default_factory=list, max_length=256)
    restored_from: UUID | None = None


def design_routes(services):
    router = APIRouter(prefix="/api/profession-design")

    @router.get("/sessions")
    def sessions():
        return services.read_design.execute(ReadDesignInput())

    @router.post("/sessions", status_code=201)
    def start(body: StartDesignBody):
        session_id = new_id()
        existing = body.definition_id is not None
        target = str(body.definition_id) if existing else new_id()
        services.start_design.execute(StartDesignInput(session_id, body.title, target, existing))
        return services.read_design.execute(ReadDesignInput(session_id))

    @router.get("/sessions/{session_id}")
    def session(session_id: UUID):
        return services.read_design.execute(ReadDesignInput(str(session_id)))

    @router.post("/sessions/{session_id}/messages", status_code=201)
    def save_message(session_id: UUID, body: SaveMessageBody):
        services.save_design_message.execute(SaveDesignMessageInput(str(session_id), str(body.message_id), body.text))
        return services.read_design.execute(ReadDesignInput(str(session_id)))

    @router.post("/sessions/{session_id}/messages/{message_id}/run", status_code=201)
    def run_message(session_id: UUID, message_id: UUID, body: RunMessageBody):
        value = RunDesignInput(str(session_id), str(message_id), str(body.connection_id),
                               str(body.expected_revision_id) if body.expected_revision_id else None,
                               str(body.source_version_id) if body.source_version_id else None)
        services.run_design.execute(value)
        return services.read_design.execute(ReadDesignInput(str(session_id)))

    @router.post("/sessions/{session_id}/check")
    def check_design(session_id: UUID, body: CheckDesignBody):
        value = CheckDesignInput(str(session_id), str(body.operation_id) if body.operation_id else None,
                                 canonical(body.semantic_reviews), str(body.restored_from) if body.restored_from else None)
        return services.check_design.execute(value)

    @router.post("/sessions/{session_id}/approve", status_code=201)
    def approve_design(session_id: UUID, body: ApproveDesignBody):
        value = ApproveDesignInput(str(session_id), str(body.expected_revision_id), body.reason,
                                   canonical(body.semantic_reviews), str(body.restored_from) if body.restored_from else None)
        return services.approve_design.execute(value)

    return router
