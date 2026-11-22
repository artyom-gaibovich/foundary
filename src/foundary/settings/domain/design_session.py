"""Сессия разработки направления и сохранённая реплика оператора."""

from dataclasses import dataclass
from typing import Protocol

from foundary.common import ApplicationError, require_uuid


def interview_text(value, limit):
    value = value.strip()
    if not value or len(value) > limit or "\x00" in value:
        raise ApplicationError("DESIGN_INPUT_INVALID", f"Введите непустой текст до {limit} символов.")
    return value


@dataclass(frozen=True)
class DesignSession:
    session_id: str
    definition_id: str
    title: str

    def __post_init__(self):
        require_uuid(self.session_id)
        require_uuid(self.definition_id)


@dataclass(frozen=True)
class DesignMessage:
    message_id: str
    session_id: str
    text: str

    def __post_init__(self):
        require_uuid(self.message_id)
        require_uuid(self.session_id)


class DesignSessionWriter(Protocol):
    def create(self, session: DesignSession, *, existing: bool) -> None: ...


class DesignMessageWriter(Protocol):
    def append(self, message: DesignMessage) -> None: ...
