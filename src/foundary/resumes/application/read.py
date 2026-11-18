"""Контракты чтения принятых версий."""

from dataclasses import dataclass
from typing import Protocol
from foundary.common import view_json


class VersionReadRepository(Protocol):
    def list(self) -> list[dict]: ...
    def get(self, version_id: str) -> dict: ...


@dataclass(frozen=True)
class ReadVersionInput:
    version_id: str | None = None


@dataclass(frozen=True)
class ReadVersionOutput:
    versions_json: str


class ReadVersionsUseCase:
    def __init__(self, versions: VersionReadRepository):
        self.versions = versions

    def execute(self, value: ReadVersionInput) -> ReadVersionOutput:
        return ReadVersionOutput(view_json([self.versions.get(value.version_id)] if value.version_id else self.versions.list()))
