"""Команды, очередь исполнителя и отдельная модель чтения операций."""

from dataclasses import dataclass
from typing import Protocol

from foundary.common import Audit, view_json
from foundary.runs.application.connections import ConnectionAvailability
from foundary.runs.domain.execution import (
    AttemptAuthority, Decision, OperationDefinition, StageDefinition, StageLease, prepare_operation,
)


class OperationCommands(Protocol):
    def prepare(self, operation: OperationDefinition) -> str: ...
    def cancel(self, operation_id: str, audit: Audit) -> None: ...
    def retry(self, operation_id: str, audit: Audit) -> None: ...
    def decide(self, operation_id: str, decision: Decision) -> None: ...


class StageQueue(Protocol):
    def claim(self, worker_id: str, supported_kinds: tuple[str, ...]) -> StageLease | None: ...
    def start(self, authority: AttemptAuthority) -> None: ...
    def heartbeat(self, authority: AttemptAuthority) -> bool: ...
    def complete(self, authority: AttemptAuthority, result_json: str) -> str: ...
    def fail(self, authority: AttemptAuthority, error_code: str) -> None: ...
    def acknowledge_cancel(self, authority: AttemptAuthority) -> None: ...
    def recover_expired(self) -> int: ...


class OperationPreparationReader(Protocol):
    def pending_executor(self, operation: OperationDefinition) -> dict | None: ...


class OperationReader(Protocol):
    def list(self, limit: int, offset: int) -> list[dict]: ...
    def detail(self, operation_id: str) -> dict: ...


@dataclass(frozen=True)
class PrepareOperationInput:
    operation_id: str
    snapshot_id: str
    snapshot_hash: str
    operation_type: str
    request_id: str
    actor: str
    reason: str
    stages: tuple[StageDefinition, ...]


@dataclass(frozen=True)
class OperationActionInput:
    operation_id: str
    actor: str
    reason: str


@dataclass(frozen=True)
class DecideOperationInput:
    operation_id: str
    decision: Decision


@dataclass(frozen=True)
class ReadOperationsInput:
    operation_id: str | None = None
    limit: int = 50
    offset: int = 0


class PrepareOperationUseCase:
    def __init__(self, commands: OperationCommands, preparation: OperationPreparationReader,
                 availability: ConnectionAvailability):
        self.commands = commands
        self.preparation = preparation
        self.availability = availability

    def execute(self, value: PrepareOperationInput) -> str:
        operation = prepare_operation(value.operation_id, value.snapshot_id, value.snapshot_hash, value.operation_type,
                                      value.request_id, value.stages, Audit(value.actor, value.reason))
        executor = self.preparation.pending_executor(operation)
        if executor is not None:
            self.availability.require_ready(executor, tuple(stage.kind for stage in value.stages))
        return self.commands.prepare(operation)


class CancelOperationUseCase:
    def __init__(self, commands: OperationCommands):
        self.commands = commands

    def execute(self, value: OperationActionInput) -> None:
        self.commands.cancel(value.operation_id, Audit(value.actor, value.reason))


class RetryOperationUseCase:
    def __init__(self, commands: OperationCommands):
        self.commands = commands

    def execute(self, value: OperationActionInput) -> None:
        self.commands.retry(value.operation_id, Audit(value.actor, value.reason))


class DecideOperationUseCase:
    def __init__(self, commands: OperationCommands):
        self.commands = commands

    def execute(self, value: DecideOperationInput) -> None:
        self.commands.decide(value.operation_id, value.decision)


class ReadOperationsUseCase:
    def __init__(self, operations: OperationReader):
        self.operations = operations

    def execute(self, value: ReadOperationsInput) -> str:
        if value.operation_id:
            return view_json(self.operations.detail(value.operation_id))
        return view_json({"operations": self.operations.list(value.limit, value.offset)})
