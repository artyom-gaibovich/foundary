"""Модели чтения материалов импорта и отдельная запись результатов извлечения."""

from psycopg.types.json import Jsonb

from foundary.common import ApplicationError, require_uuid

SOURCE_KINDS = "f.provenance->>'contract' = 'resume-source/1' AND f.provenance->>'kind' IN ('resume_upload', 'resume_pasted_text')"
SOURCE_COLUMNS = "f.artifact_id, f.original_name, f.media_type, f.byte_size, f.checksum, f.provenance, f.created_at"


class PostgresResumeSources:
    def __init__(self, db):
        self.db = db

    def get(self, artifact_id):
        require_uuid(artifact_id)
        with self.db.connection() as conn:
            row = conn.execute(f"""
                SELECT {SOURCE_COLUMNS}, e.body AS extraction
                FROM file_artifacts f LEFT JOIN resume_source_extractions e USING (artifact_id)
                WHERE {SOURCE_KINDS} AND f.artifact_id=%s
                """, (artifact_id,)).fetchone()
        if row is None:
            raise ApplicationError("RESUME_SOURCE_NOT_FOUND", "Исходный материал резюме не найден.", 404)
        return row

    def list(self):
        with self.db.connection() as conn:
            return conn.execute(f"""
                SELECT {SOURCE_COLUMNS}, coalesce(e.body->>'status', 'pending') AS status
                FROM file_artifacts f LEFT JOIN resume_source_extractions e USING (artifact_id)
                WHERE {SOURCE_KINDS} ORDER BY f.created_at DESC, f.artifact_id
                """).fetchall()


class PostgresExtractionResults:
    def __init__(self, db):
        self.db = db

    def record(self, artifact_id, result):
        with self.db.connection(write=True) as conn:
            conn.execute("""
                INSERT INTO resume_source_extractions(artifact_id,body) VALUES (%s,%s)
                ON CONFLICT (artifact_id) DO NOTHING
                """, (artifact_id, Jsonb(result)))
