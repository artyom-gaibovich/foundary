"""Контракты чтения принятых версий."""

from dataclasses import dataclass
from typing import Protocol


class VersionReadRepository(Protocol):
    def list(self) -> list[dict]: ...
    def get(self, version_id: str) -> dict: ...


@dataclass(frozen=True)
class ReadVersionInput:
    version_id: str | None = None


@dataclass(frozen=True)
class ReadVersionOutput:
    versions: tuple[dict, ...]


class ReadVersionsUseCase:
    def __init__(self, versions: VersionReadRepository):
        self.versions = versions

    def execute(self, value: ReadVersionInput) -> ReadVersionOutput:
        return ReadVersionOutput(tuple([self.versions.get(value.version_id)] if value.version_id else self.versions.list()))
