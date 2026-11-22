"""Создание сессии, сохранение реплики и чтение разговора."""

from dataclasses import dataclass
from typing import Protocol

from foundary.common import require_uuid
from foundary.settings.domain.design_session import (
    DesignMessage, DesignMessageWriter, DesignSession, DesignSessionWriter, interview_text,
)


class DesignReader(Protocol):
    def list_sessions(self) -> list[dict]: ...
    def session(self, session_id: str) -> dict: ...


@dataclass(frozen=True)
class StartDesignInput:
    session_id: str
    title: str
    definition_id: str
    existing: bool


class StartDesignUseCase:
    def __init__(self, sessions: DesignSessionWriter):
        self.sessions = sessions

    def execute(self, value: StartDesignInput) -> None:
        session = DesignSession(value.session_id, value.definition_id, interview_text(value.title, 200))
        self.sessions.create(session, existing=value.existing)


@dataclass(frozen=True)
class SaveDesignMessageInput:
    session_id: str
    message_id: str
    text: str


class SaveDesignMessageUseCase:
    def __init__(self, messages: DesignMessageWriter):
        self.messages = messages

    def execute(self, value: SaveDesignMessageInput) -> None:
        message = DesignMessage(value.message_id, value.session_id, interview_text(value.text, 20000))
        self.messages.append(message)


@dataclass(frozen=True)
class ReadDesignInput:
    session_id: str | None = None


class ReadDesignUseCase:
    def __init__(self, designs: DesignReader):
        self.designs = designs

    def execute(self, value: ReadDesignInput) -> dict:
        if value.session_id is None:
            return {"sessions": self.designs.list_sessions()}
        require_uuid(value.session_id)
        return self.designs.session(value.session_id)
