"""Принятая версия — неизменяемое целое содержание с устойчивыми id."""

from dataclasses import dataclass
from typing import Protocol
from foundary.common import Audit, ApplicationError, canonical, checksum, require_uuid
from foundary.resumes.domain.validation import validate_document


@dataclass(frozen=True)
class AcceptedVersion:
    version_id: str
    resume_id: str
    candidate_id: str
    structure_revision_id: str
    document_json: str
    checksum: str
    audit: Audit
    parent_version_id: str | None = None


class VersionWriteRepository(Protocol):
    def append(self, version: AcceptedVersion) -> None: ...


def create_version(document, definition, audit, parent_version_id=None, parent_identity=None):
    validate_document(definition, document)
    for key in ("version_id", "resume_id", "document_id", "candidate_id", "structure_revision_id"):
        require_uuid(document[key])
    for entity in document["entities"]:
        require_uuid(entity["id"])
    if parent_version_id:
        require_uuid(parent_version_id)
        if parent_version_id == document["version_id"]:
            raise ApplicationError("VERSION_IMMUTABLE", "Правка требует нового идентификатора версии.", 409)
        if parent_identity != (document["resume_id"], document["candidate_id"]):
            raise ApplicationError("PARENT_VERSION_INVALID", "Исходная версия не принадлежит этому резюме.")
    return AcceptedVersion(document["version_id"], document["resume_id"], document["candidate_id"], document["structure_revision_id"], canonical(document), checksum(document), audit, parent_version_id)
