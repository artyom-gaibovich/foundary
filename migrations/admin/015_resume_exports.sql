-- Реестр выпусков отделяет рендер приложения от произвольных вложений.
CREATE TABLE resume_exports (
    artifact_id uuid PRIMARY KEY REFERENCES file_artifacts(artifact_id),
    format text NOT NULL CHECK (format IN ('markdown', 'pdf', 'docx'))
);
CREATE TRIGGER resume_exports_immutable BEFORE UPDATE OR DELETE ON resume_exports
    FOR EACH ROW EXECUTE FUNCTION admin_immutable();
CREATE INDEX file_version_artifacts ON file_artifacts(version_id, created_at DESC);
