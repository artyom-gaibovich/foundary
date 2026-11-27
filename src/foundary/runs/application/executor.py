"""Вход исполнителя отделён от секретных полномочий очереди."""

from dataclasses import dataclass
from threading import Event
from typing import Protocol

from foundary.common import ApplicationError
from foundary.runs.domain.execution import ERROR_MESSAGES


RESUME_PARSE_FAILURES = {
    "structure": "RESUME_PARSE_STRUCTURE_INVALID",
    "evidence": "RESUME_PARSE_EVIDENCE_INVALID",
}
RESUME_PARSE_REPAIRABLE = frozenset((*RESUME_PARSE_FAILURES.values(), "RESUME_PARSE_FORMAT_INVALID"))


def result_error_code(error: ApplicationError) -> str:
    if error.code != "EXECUTOR_RESPONSE_INVALID":
        return error.code
    for detail in error.details:
        reason = detail.get("resume_parse_failure")
        if isinstance(reason, str) and reason in RESUME_PARSE_FAILURES:
            return RESUME_PARSE_FAILURES[reason]
    return error.code


@dataclass(frozen=True)
class ExecuteStageInput:
    operation_id: str
    stage_id: str
    attempt_id: str
    fencing_counter: int
    kind: str
    input_hash: str
    input_json: str
    snapshot_id: str
    snapshot_hash: str
    snapshot_json: str
    dependency_results_json: str
    decisions_json: str
    deadline_seconds: float


class StageExecutor(Protocol):
    def execute(self, value: ExecuteStageInput, stop: Event) -> str:
        """Возвращает проверенный JSON результата этапа и отслеживает остановку."""
        ...


class StageExecutionError(Exception):
    def __init__(self, code: str):
        self.code = code if code in ERROR_MESSAGES else "EXECUTOR_FAILED"
        super().__init__(self.code)
