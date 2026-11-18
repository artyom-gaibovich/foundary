"""Метаданные исходного или выходного файла и порты хранения."""

from dataclasses import dataclass
from typing import Protocol


@dataclass(frozen=True)
class FileArtifact:
    artifact_id: str
    relative_path: str
    original_name: str
    media_type: str
    byte_size: int
    checksum: str
    provenance_json: str
    version_id: str | None = None
    snapshot_id: str | None = None


class FileWriteRepository(Protocol):
    def append(self, artifact: FileArtifact, content: bytes) -> None: ...
