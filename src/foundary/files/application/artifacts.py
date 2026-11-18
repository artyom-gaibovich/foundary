"""Приём и проверяемое чтение файлов без использования исходного имени как пути."""

from dataclasses import dataclass
from typing import Protocol
import hashlib
from foundary.common import ApplicationError, canonical, new_id
from foundary.files.domain.artifact import FileArtifact, FileWriteRepository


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
        if len(value.content) > 10 * 1024 * 1024:
            raise ApplicationError("FILE_TOO_LARGE", "Размер файла превышает 10 MiB.", 413)
        if not value.original_name or len(value.original_name) > 512:
            raise ApplicationError("FILE_NAME_INVALID", "Проверьте имя исходного файла.")
        import json
        provenance = json.loads(value.provenance_json)
        if not isinstance(provenance, dict) or not provenance.get("kind"):
            raise ApplicationError("PROVENANCE_REQUIRED", "Укажите происхождение файла.")
        artifact_id = new_id()
        digest = hashlib.sha256(value.content).hexdigest()
        artifact = FileArtifact(artifact_id, artifact_id, value.original_name, value.media_type, len(value.content), digest, canonical(provenance), value.version_id, value.snapshot_id)
        self.files.append(artifact, value.content)
        return SaveFileOutput(artifact_id, digest)


@dataclass(frozen=True)
class ReadFileInput:
    artifact_id: str


@dataclass(frozen=True)
class ReadFileOutput:
    metadata: dict
    content: bytes


class ReadFileUseCase:
    def __init__(self, files: FileReadRepository):
        self.files = files

    def execute(self, value: ReadFileInput) -> ReadFileOutput:
        meta, content = self.files.read(value.artifact_id)
        return ReadFileOutput(meta, content)
