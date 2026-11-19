"""Потребитель принятого решения записывает версию под ключом события."""

import json
from typing import Protocol

from foundary.common import ApplicationError, Audit, checksum
from foundary.resumes.application.accept import DefinitionReadPort, ParentReadPort
from foundary.resumes.domain.version import AcceptedVersion, create_version
from foundary.runs.domain.acceptance import ResumeResultAccepted


class AcceptedResultWriter(Protocol):
    def append_from_result(self, version: AcceptedVersion, operation_id: str, decision_id: str, request_hash: str) -> str: ...


class AcceptResumeResultUseCase:
    def __init__(self, definitions: DefinitionReadPort, writer: AcceptedResultWriter, parents: ParentReadPort):
        self.definitions, self.writer, self.parents = definitions, writer, parents

    def execute(self, event: ResumeResultAccepted) -> str:
        payload = json.loads(event.payload_json)
        if checksum(payload) != event.request_hash:
            raise ApplicationError("REQUEST_MISMATCH", "Сохранённое решение не совпадает с событием принятия.", 409)
        document = payload["document"]
        revision = document.get("structure_revision_id")
        if not revision:
            raise ApplicationError("DOCUMENT_INVALID", "В результате не указана структура резюме.")
        definition = self.definitions.get(revision)["body"]
        parent_id = payload["parent_version_id"]
        parent = self.parents.parent_identity(parent_id) if parent_id else None
        version = create_version(document, definition, Audit(payload["actor"], payload["reason"]), parent_id, parent)
        return self.writer.append_from_result(version, event.operation_id, event.decision_id, event.request_hash)
