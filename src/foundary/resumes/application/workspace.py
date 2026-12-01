"""Запросы рабочего пространства и команды жизненного цикла."""

from dataclasses import dataclass
from typing import Protocol


@dataclass(frozen=True)
class WorkspaceQuery:
    search: str
    direction: str | None
    kind: str | None
    archived: bool
    oldest_first: bool
    page: int
    size: int


class WorkspaceReader(Protocol):
    def candidates(self) -> list[dict]: ...
    def version_options(self) -> list[dict]: ...
    def list(self, query: WorkspaceQuery) -> dict: ...
    def groups(self, resume_id: str, archived: bool, page: int) -> dict: ...
    def history(self, resume_id: str, kind: str, key: str, page: int) -> dict: ...
    def version(self, version_id: str) -> dict: ...


class WorkspaceWriter(Protocol):
    def set_archived(self, object_id: str, *, version: bool, archived: bool) -> None: ...
    def delete(self, object_id: str, *, version: bool) -> None: ...
