"""Приём и проверяемое чтение файлов без использования исходного имени как пути."""

from dataclasses import dataclass
from typing import Protocol
from foundary.common import view_json
from foundary.files.domain.artifact import FileWriteRepository, create_file


class FileReadRepository(Protocol):
    def read(self, artifact_id: str) -> tuple[dict, bytes]: ...


@dataclass(frozen=True)
class SaveFileInput:
    content: bytes
    original_name: str
    media_type: str
    provenance_json: str
    version_id: str | None = None
    snapshot_id: str | None = None


@dataclass(frozen=True)
class SaveFileOutput:
    artifact_id: str
    checksum: str


class SaveFileUseCase:
    def __init__(self, files: FileWriteRepository):
        self.files = files

    def execute(self, value: SaveFileInput) -> SaveFileOutput:
        artifact = create_file(value.content, value.original_name, value.media_type, value.provenance_json, value.version_id, value.snapshot_id)
        self.files.append(artifact, value.content)
        return SaveFileOutput(artifact.artifact_id, artifact.checksum)


@dataclass(frozen=True)
class ReadFileInput:
    artifact_id: str


@dataclass(frozen=True)
class ReadFileOutput:
    metadata_json: str
    content: bytes


class ReadFileUseCase:
    def __init__(self, files: FileReadRepository):
        self.files = files

    def execute(self, value: ReadFileInput) -> ReadFileOutput:
        meta, content = self.files.read(value.artifact_id)
        return ReadFileOutput(view_json(meta), content)
