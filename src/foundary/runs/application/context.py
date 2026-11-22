"""Сценарии сохранения контекста и чтения истории без текущих настроек."""

from dataclasses import dataclass
from typing import Protocol
import json
from foundary.common import ApplicationError, view_json
from foundary.runs.application.connections import FreezeConnectionUseCase
from foundary.runs.domain.snapshot import SnapshotWriteRepository, ArtifactWriteRepository, create_snapshot, create_artifact


class RunReadRepository(Protocol):
    def context(self, snapshot_id: str) -> dict: ...


class UnavailableHistoryReadRepository(Protocol):
    def unavailable_references(self) -> list[dict]: ...


@dataclass(frozen=True)
class SaveSnapshotInput:
    snapshot_id: str
    operation_id: str
    body_json: str
    actor: str
    reason: str
    connection_id: str | None = None
    demand_snapshot_id: str | None = None


@dataclass(frozen=True)
class SaveArtifactInput:
    artifact_id: str
    snapshot_id: str
    kind: str
    body_json: str
    actor: str
    reason: str


@dataclass(frozen=True)
class SavedOutput:
    id: str
    checksum: str


class SaveSnapshotUseCase:
    def __init__(self, snapshots: SnapshotWriteRepository, connections: FreezeConnectionUseCase, read_demand=None):
        self.snapshots = snapshots
        self.connections = connections
        self.read_demand = read_demand

    def execute(self, value: SaveSnapshotInput) -> SavedOutput:
        body = json.loads(value.body_json)
        if value.demand_snapshot_id:
            if body.get("demand") not in (None, {}):
                raise ApplicationError("DEMAND_INPUT_CONFLICT", "Передайте содержимое спроса или идентификатор снимка.")
            if self.read_demand is None:
                raise ApplicationError("DEMAND_SNAPSHOT_NOT_FOUND", "Снимок спроса не найден.", 404)
            demand = self.read_demand(value.demand_snapshot_id)
            body["demand"] = {**demand["body"], "snapshot_id": value.demand_snapshot_id,
                              "checksum": demand["checksum"]}
        managed = value.connection_id is not None
        if managed:
            if body.get("executor") not in (None, {}):
                raise ApplicationError("EXECUTOR_CONFIG_INVALID", "Для подключения передайте только его идентификатор.")
            body["executor"] = self.connections.execute(value.connection_id)
        snapshot = create_snapshot(value.snapshot_id, value.operation_id, body, value.actor, value.reason,
                                   managed_executor=managed)
        self.snapshots.append(snapshot)
        return SavedOutput(snapshot.snapshot_id, snapshot.checksum)


class SaveArtifactUseCase:
    def __init__(self, artifacts: ArtifactWriteRepository):
        self.artifacts = artifacts

    def execute(self, value: SaveArtifactInput) -> SavedOutput:
        artifact = create_artifact(value.artifact_id, value.snapshot_id, value.kind, json.loads(value.body_json), value.actor, value.reason)
        self.artifacts.append(artifact)
        return SavedOutput(artifact.artifact_id, artifact.checksum)


@dataclass(frozen=True)
class ReadContextInput:
    snapshot_id: str


@dataclass(frozen=True)
class ReadContextOutput:
    context_json: str


class ReadContextUseCase:
    def __init__(self, runs: RunReadRepository):
        self.runs = runs

    def execute(self, value: ReadContextInput) -> ReadContextOutput:
        return ReadContextOutput(view_json(self.runs.context(value.snapshot_id)))


@dataclass(frozen=True)
class ReadUnavailableInput:
    pass


@dataclass(frozen=True)
class ReadUnavailableOutput:
    references_json: str


class ReadUnavailableUseCase:
    def __init__(self, history: UnavailableHistoryReadRepository):
        self.history = history

    def execute(self, value: ReadUnavailableInput) -> ReadUnavailableOutput:
        return ReadUnavailableOutput(view_json(self.history.unavailable_references()))
