"""Принятая версия — неизменяемое целое содержание с устойчивыми id."""

from dataclasses import dataclass
from typing import Protocol
from foundary.common import Audit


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
