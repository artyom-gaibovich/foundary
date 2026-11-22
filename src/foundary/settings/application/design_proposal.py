"""Чтение проверки предложения и явное утверждение черновика."""

from dataclasses import dataclass
from typing import Protocol

from foundary.common import ApplicationError, Audit, require_uuid
from foundary.settings.application.workspaces import review_pairs


@dataclass(frozen=True)
class CheckDesignInput:
    session_id: str
    operation_id: str | None
    reviews_json: str = "[]"
    restored_from: str | None = None


class DesignCheckReader(Protocol):
    def check(self, session_id: str, operation_id: str | None, reviews: dict, restored_from: str | None) -> dict: ...


class CheckDesignUseCase:
    def __init__(self, reader: DesignCheckReader):
        self.reader = reader

    def execute(self, value: CheckDesignInput) -> dict:
        require_uuid(value.session_id)
        if value.operation_id is not None:
            require_uuid(value.operation_id)
        if value.restored_from is not None:
            require_uuid(value.restored_from)
            if value.operation_id is not None:
                raise ApplicationError("DESIGN_INPUT_INVALID", "Выберите предложение или сохранённую редакцию.")
        return self.reader.check(value.session_id, value.operation_id, review_pairs(value.reviews_json), value.restored_from)


@dataclass(frozen=True)
class ApproveDesignInput:
    session_id: str
    expected_revision_id: str
    reason: str
    reviews_json: str
    restored_from: str | None = None


class DesignApprovalWriter(Protocol):
    def approve(self, session_id: str, expected_revision_id: str, audit: Audit, reviews: dict,
                restored_from: str | None) -> dict: ...


class ApproveDesignUseCase:
    def __init__(self, writer: DesignApprovalWriter):
        self.writer = writer

    def execute(self, value: ApproveDesignInput) -> dict:
        require_uuid(value.session_id)
        require_uuid(value.expected_revision_id)
        if value.restored_from is not None:
            require_uuid(value.restored_from)
        return self.writer.approve(value.session_id, value.expected_revision_id,
                                   Audit("local_operator", value.reason), review_pairs(value.reviews_json), value.restored_from)
