"""Полная неизменяемая редакция профессиональных настроек."""

from dataclasses import dataclass
from typing import Protocol
from foundary.common import Audit


@dataclass(frozen=True)
class SettingsRevision:
    revision_id: str
    definition_id: str
    kind: str
    body_json: str
    checksum: str
    audit: Audit
    restored_from: str | None = None


class SettingsWriteRepository(Protocol):
    def append(self, revision: SettingsRevision) -> None: ...


@dataclass(frozen=True)
class WorkspaceUpdate:
    revision: SettingsRevision
    key: str
    expected_revision_id: str | None
    stage: str


class WorkspaceWriteRepository(Protocol):
    def save(self, update: WorkspaceUpdate) -> dict: ...
