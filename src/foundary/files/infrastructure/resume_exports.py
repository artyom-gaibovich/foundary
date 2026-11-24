"""Регистрация выпусков с привязкой к принятой версии и файловому тому."""

from foundary.common import ApplicationError, canonical
from foundary.files.domain.artifact import create_file
from foundary.files.infrastructure.local import LocalFileReader, LocalFileWriter


class PostgresResumeExports:
    def __init__(self, db, root):
        self.db = db
        self.writer = LocalFileWriter(db, root)
        self.reader = LocalFileReader(db, root)

    def append(self, version_id, name, filename, media_type, content):
        artifact = create_file(content, filename, media_type,
                               canonical({"kind": "resume_export", "format": name}), version_id)

        def register(conn, artifact_id):
            conn.execute("INSERT INTO resume_exports(artifact_id,format) VALUES (%s,%s)", (artifact_id, name))

        self.writer.append(artifact, content, register=register)
        return {"artifact_id": artifact.artifact_id, "format": name, "original_name": filename}

    def list(self, version_id):
        with self.db.connection() as conn:
            return conn.execute("""
                SELECT f.artifact_id,e.format,f.original_name,f.created_at,f.byte_size,f.checksum
                FROM resume_exports e JOIN file_artifacts f USING (artifact_id)
                WHERE f.version_id=%s ORDER BY f.created_at DESC,f.artifact_id
                """, (version_id,)).fetchall()

    def read(self, version_id, artifact_id):
        with self.db.connection() as conn:
            registered = conn.execute("""
                SELECT 1 FROM resume_exports e JOIN file_artifacts f USING (artifact_id)
                WHERE f.version_id=%s AND f.artifact_id=%s
                """, (version_id, artifact_id)).fetchone()
        if registered is None:
            raise ApplicationError("EXPORT_NOT_FOUND", "Выпуск для этой версии не найден.", 404)
        return self.reader.read(artifact_id)
