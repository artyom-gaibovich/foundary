"""Сохранение полной редакции и чтение истории через отдельные порты."""

from dataclasses import dataclass
from typing import Protocol
import json
from foundary.common import Audit, canonical, checksum, require_uuid, view_json
from foundary.settings.domain.revision import SettingsRevision, SettingsWriteRepository


class SettingsReadRepository(Protocol):
    def get(self, revision_id: str) -> dict: ...
    def history(self, definition_id: str) -> list[dict]: ...


@dataclass(frozen=True)
class SaveSettingsInput:
    revision_id: str
    definition_id: str
    kind: str
    body_json: str
    actor: str
    reason: str
    restored_from: str | None = None


@dataclass(frozen=True)
class SaveSettingsOutput:
    revision_id: str


class SaveSettingsUseCase:
    def __init__(self, revisions: SettingsWriteRepository, validate):
        self.revisions, self.validate = revisions, validate

    def execute(self, value: SaveSettingsInput) -> SaveSettingsOutput:
        require_uuid(value.revision_id)
        require_uuid(value.definition_id)
        body = json.loads(value.body_json)
        self.validate(value.kind, value.revision_id, value.definition_id, body)
        self.revisions.append(SettingsRevision(value.revision_id, value.definition_id, value.kind, canonical(body), checksum(body), Audit(value.actor, value.reason), value.restored_from))
        return SaveSettingsOutput(value.revision_id)


@dataclass(frozen=True)
class ReadSettingsInput:
    id: str
    history: bool = False


@dataclass(frozen=True)
class ReadSettingsOutput:
    content_json: str


class ReadSettingsUseCase:
    def __init__(self, revisions: SettingsReadRepository):
        self.revisions = revisions

    def execute(self, value: ReadSettingsInput) -> ReadSettingsOutput:
        result = self.revisions.history(value.id) if value.history else self.revisions.get(value.id)
        return ReadSettingsOutput(view_json(result))
