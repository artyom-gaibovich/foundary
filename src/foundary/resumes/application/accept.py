"""Принятие новой редакции без изменения прежней."""

from dataclasses import dataclass
from typing import Protocol
import json
from foundary.common import Audit
from foundary.resumes.domain.version import VersionWriteRepository, create_version


class DefinitionReadPort(Protocol):
    def get(self, revision_id: str) -> dict: ...


class ParentReadPort(Protocol):
    def parent_identity(self, version_id: str) -> tuple[str, str] | None: ...


@dataclass(frozen=True)
class AcceptInput:
    document_json: str
    actor: str
    reason: str
    parent_version_id: str | None = None


@dataclass(frozen=True)
class AcceptOutput:
    version_id: str
    checksum: str


class AcceptVersionUseCase:
    def __init__(self, definitions: DefinitionReadPort, versions: VersionWriteRepository, parents: ParentReadPort):
        self.definitions, self.versions, self.parents = definitions, versions, parents

    def execute(self, value: AcceptInput) -> AcceptOutput:
        doc = json.loads(value.document_json)
        definition = self.definitions.get(doc["structure_revision_id"])["body"]
        parent = self.parents.parent_identity(value.parent_version_id) if value.parent_version_id else None
        version = create_version(doc, definition, Audit(value.actor, value.reason), value.parent_version_id, parent)
        self.versions.append(version)
        return AcceptOutput(version.version_id, version.checksum)
