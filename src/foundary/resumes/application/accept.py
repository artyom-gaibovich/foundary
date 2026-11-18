"""Принятие новой редакции без изменения прежней."""

from dataclasses import dataclass
from typing import Protocol
import json
from foundary.common import Audit, ApplicationError, canonical, checksum, require_uuid
from foundary.resumes.domain.version import AcceptedVersion, VersionWriteRepository
from foundary.resumes.domain.validation import validate_document


class DefinitionReadPort(Protocol):
    def get(self, revision_id: str) -> dict: ...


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
    def __init__(self, definitions: DefinitionReadPort, versions: VersionWriteRepository):
        self.definitions, self.versions = definitions, versions

    def execute(self, value: AcceptInput) -> AcceptOutput:
        doc = json.loads(value.document_json)
        definition = self.definitions.get(doc["structure_revision_id"])["body"]
        validate_document(definition, doc)
        for key in ("version_id", "resume_id", "document_id", "candidate_id", "structure_revision_id"):
            require_uuid(doc[key])
        for entity in doc["entities"]:
            require_uuid(entity["id"])
        if value.parent_version_id:
            require_uuid(value.parent_version_id)
            if value.parent_version_id == doc["version_id"]:
                raise ApplicationError("VERSION_IMMUTABLE", "Правка требует нового идентификатора версии.", 409)
        version = AcceptedVersion(doc["version_id"], doc["resume_id"], doc["candidate_id"], doc["structure_revision_id"], canonical(doc), checksum(doc), Audit(value.actor, value.reason), value.parent_version_id)
        self.versions.append(version)
        return AcceptOutput(version.version_id, version.checksum)
