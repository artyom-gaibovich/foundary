"""Метаданные исходного или выходного файла и порты хранения."""

from dataclasses import dataclass
from typing import Protocol
import hashlib
import json
from foundary.common import ApplicationError, canonical, new_id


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


def create_file(content, original_name, media_type, provenance_json, version_id=None, snapshot_id=None):
    if len(content) > 10 * 1024 * 1024:
        raise ApplicationError("FILE_TOO_LARGE", "Размер файла превышает 10 MiB.", 413)
    if not original_name or len(original_name) > 512:
        raise ApplicationError("FILE_NAME_INVALID", "Проверьте имя исходного файла.")
    provenance = json.loads(provenance_json)
    if not isinstance(provenance, dict) or not provenance.get("kind"):
        raise ApplicationError("PROVENANCE_REQUIRED", "Укажите происхождение файла.")
    artifact_id = new_id()
    return FileArtifact(artifact_id, artifact_id, original_name, media_type, len(content), hashlib.sha256(content).hexdigest(), canonical(provenance), version_id, snapshot_id)
