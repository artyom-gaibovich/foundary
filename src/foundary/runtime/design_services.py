"""Сборка сценариев направления и их атомарных операций с редактором и очередью."""

from contextlib import contextmanager
from dataclasses import dataclass
from importlib.resources import files
import json

from foundary.runs.infrastructure.execution import PostgresOperationCommands
from foundary.runs.infrastructure.postgres import PostgresSnapshotWriter
from foundary.settings.application.design_interview import RunDesignUseCase
from foundary.settings.application.design_proposal import ApproveDesignUseCase, CheckDesignUseCase
from foundary.settings.application.workspaces import EditSettingsUseCase
from foundary.settings.infrastructure.design_interview import PostgresDesignRunReader, PostgresDesignRunWriter
from foundary.settings.infrastructure.design_proposal import PostgresDesignCheckReader, PostgresDesignDecisions
from foundary.settings.infrastructure.workspaces import PostgresWorkspaceReader, PostgresWorkspaceWriter


@dataclass(frozen=True)
class Transaction:
    conn: object

    @contextmanager
    def connection(self, *, write=False):
        yield self.conn


def persist_operation(conn, snapshot, operation):
    transaction = Transaction(conn)
    PostgresSnapshotWriter(transaction).append(snapshot)
    return PostgresOperationCommands(transaction).prepare(operation)


def edit_workspace(conn, value):
    transaction = Transaction(conn)
    edit = EditSettingsUseCase(PostgresWorkspaceReader(transaction), PostgresWorkspaceWriter(transaction))
    return json.loads(edit.execute(value))


@dataclass(frozen=True)
class ConnectedStageExecutor:
    connection: object
    availability: object

    def freeze(self, connection_id, kind):
        executor = self.connection.execute(connection_id)
        self.availability.require_ready(executor, (kind,))
        return executor


def design_services(db, connection, availability, resumes):
    methodology = files("foundary.settings").joinpath("profession-design", "SKILL.md").read_text(encoding="utf-8")
    _, _, instructions = methodology.split("---", maxsplit=2)
    instructions = instructions.split("## Версионирование", 1)[0].strip()
    decisions = PostgresDesignDecisions(db, edit_workspace)
    return (
        RunDesignUseCase(PostgresDesignRunReader(db), PostgresDesignRunWriter(db, persist_operation, instructions),
                         ConnectedStageExecutor(connection, availability), resumes),
        CheckDesignUseCase(PostgresDesignCheckReader(db)),
        ApproveDesignUseCase(decisions),
        decisions.accept,
    )
