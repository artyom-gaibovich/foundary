"""Запуск этапа интервью с выбранным исполнителем и неизменяемым контекстом."""

from dataclasses import dataclass
from typing import Protocol

from foundary.common import Audit, require_uuid
from foundary.settings.domain.design_proposal import STAGE_KIND


@dataclass(frozen=True)
class RunDesignInput:
    session_id: str
    message_id: str
    connection_id: str
    expected_revision_id: str | None
    source_version_id: str | None

    def __post_init__(self):
        for identity in (self.session_id, self.message_id, self.connection_id):
            require_uuid(identity)
        for identity in (self.expected_revision_id, self.source_version_id):
            if identity is not None:
                require_uuid(identity)


class DesignRunWriter(Protocol):
    def launch(self, value: RunDesignInput, executor: dict, source: dict | None, audit: Audit) -> None: ...


class DesignRunReader(Protocol):
    def launched(self, value: RunDesignInput) -> bool: ...


class DesignExecutor(Protocol):
    def freeze(self, connection_id: str, kind: str) -> dict: ...


class DesignSource(Protocol):
    def get(self, version_id: str) -> dict: ...


class RunDesignUseCase:
    def __init__(self, reader: DesignRunReader, writer: DesignRunWriter, executor: DesignExecutor, sources: DesignSource):
        self.reader = reader
        self.writer = writer
        self.executor = executor
        self.sources = sources

    def execute(self, value: RunDesignInput) -> None:
        if self.reader.launched(value):
            return
        executor = self.executor.freeze(value.connection_id, STAGE_KIND)
        source = self.sources.get(value.source_version_id)["body"] if value.source_version_id else None
        self.writer.launch(value, executor, source, Audit("local_operator", "Продолжение интервью"))
