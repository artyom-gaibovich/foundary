-- Результат извлечения привязан к неизменяемому исходному материалу.
CREATE TABLE resume_source_extractions (
    artifact_id uuid PRIMARY KEY REFERENCES file_artifacts(artifact_id),
    body jsonb NOT NULL CHECK (jsonb_typeof(body) = 'object'),
    created_at timestamptz NOT NULL DEFAULT now()
);
CREATE TRIGGER resume_extractions_immutable BEFORE UPDATE OR DELETE ON resume_source_extractions
    FOR EACH ROW EXECUTE FUNCTION admin_immutable();
CREATE INDEX resume_file_sources ON file_artifacts(created_at)
    WHERE provenance->>'contract' = 'resume-source/1' AND provenance->>'kind' IN ('resume_upload', 'resume_pasted_text');
CREATE INDEX resume_file_identity ON file_artifacts((provenance->>'resume_id'))
    WHERE provenance->>'contract' = 'resume-source/1' AND provenance->>'kind' IN ('resume_upload', 'resume_pasted_text');
