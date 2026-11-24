"""Постоянный файловый том с запретом ссылок и проверкой содержимого."""

from pathlib import Path
import hashlib
import os
import json
from psycopg.types.json import Jsonb
from foundary.common import ApplicationError, require_uuid


def safe_file(root: Path, relative_path: str) -> Path:
    require_uuid(relative_path)
    path = root / relative_path
    if path.is_symlink() or path.parent.resolve() != root.resolve():
        raise ApplicationError("FILE_PATH_INVALID", "Недопустимый путь файла.")
    return path


def read_verified(root: Path, meta: dict) -> bytes:
    path = safe_file(root, meta["relative_path"])
    try:
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW)
        with os.fdopen(fd, "rb") as stream:
            content = stream.read()
    except OSError:
        raise ApplicationError("FILE_UNAVAILABLE", "Файл отсутствует или недоступен. Восстановите согласованную копию.", 409) from None
    if len(content) != meta["byte_size"] or hashlib.sha256(content).hexdigest() != meta["checksum"]:
        raise ApplicationError("FILE_CHECKSUM_MISMATCH", "Содержание файла не совпадает с принятой записью.", 409)
    return content


class LocalFileWriter:
    def __init__(self, db, root):
        self.db, self.root = db, Path(root)

    def append(self, artifact, content, *, register=None):
        self.root.mkdir(parents=True, exist_ok=True)
        path = safe_file(self.root, artifact.relative_path)
        # Барьер берётся до записи файла: backup видит согласованные БД и том.
        with self.db.connection(write=True) as conn:
            stream = path.open("xb")
            try:
                with stream:
                    stream.write(content)
                    stream.flush()
                    os.fsync(stream.fileno())
                conn.execute("INSERT INTO file_artifacts(artifact_id,relative_path,original_name,media_type,byte_size,checksum,provenance,version_id,snapshot_id) VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s)", (artifact.artifact_id, artifact.relative_path, artifact.original_name, artifact.media_type, artifact.byte_size, artifact.checksum, Jsonb(json.loads(artifact.provenance_json)), artifact.version_id, artifact.snapshot_id))
                if register is not None:
                    register(conn, artifact.artifact_id)
            except Exception:
                path.unlink(missing_ok=True)
                raise


class LocalFileReader:
    def __init__(self, db, root):
        self.db, self.root = db, Path(root)

    def read(self, artifact_id):
        require_uuid(artifact_id)
        with self.db.connection() as conn:
            row = conn.execute("SELECT * FROM file_artifacts WHERE artifact_id=%s", (artifact_id,)).fetchone()
        if not row:
            raise ApplicationError("FILE_NOT_FOUND", "Запись файла не найдена.", 404)
        return row, read_verified(self.root, row)
