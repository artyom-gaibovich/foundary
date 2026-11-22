-- Черновики и отчёты адресуются по неизменяемой редакции документа.
CREATE TABLE resume_review_drafts (
    draft_id uuid PRIMARY KEY,
    source_artifact_id uuid REFERENCES file_artifacts(artifact_id),
    previous_draft_id uuid UNIQUE REFERENCES resume_review_drafts(draft_id),
    parent_version_id uuid REFERENCES resume_versions(version_id),
    parse_operation_id uuid UNIQUE REFERENCES run_operations(operation_id),
    structure_revision_id uuid NOT NULL REFERENCES settings_revisions(revision_id),
    document jsonb NOT NULL CHECK (jsonb_typeof(document) = 'object' AND document->>'version_id'=draft_id::text),
    rules jsonb NOT NULL CHECK (jsonb_typeof(rules) = 'array'),
    questions jsonb NOT NULL CHECK (jsonb_typeof(questions) = 'array'),
    missing_pages integer[] NOT NULL DEFAULT '{}',
    created_at timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX resume_review_source_idx ON resume_review_drafts(source_artifact_id,created_at DESC);
CREATE TRIGGER resume_review_drafts_immutable BEFORE UPDATE OR DELETE ON resume_review_drafts
    FOR EACH ROW EXECUTE FUNCTION admin_immutable();

CREATE TABLE resume_import_operations (
    operation_id uuid PRIMARY KEY REFERENCES run_operations(operation_id),
    source_artifact_id uuid REFERENCES file_artifacts(artifact_id),
    draft_id uuid REFERENCES resume_review_drafts(draft_id),
    CHECK (source_artifact_id IS NOT NULL OR draft_id IS NOT NULL)
);
CREATE INDEX resume_import_operations_source_idx ON resume_import_operations(source_artifact_id);
CREATE INDEX resume_import_operations_draft_idx ON resume_import_operations(draft_id);
CREATE TRIGGER resume_import_operations_immutable BEFORE UPDATE OR DELETE ON resume_import_operations
    FOR EACH ROW EXECUTE FUNCTION admin_immutable();

CREATE TABLE resume_input_reports (
    report_id uuid PRIMARY KEY,
    draft_id uuid NOT NULL REFERENCES resume_review_drafts(draft_id),
    method text NOT NULL CHECK (method IN ('deterministic', 'llm', 'human')),
    operation_id uuid UNIQUE REFERENCES run_operations(operation_id),
    body jsonb NOT NULL CHECK (jsonb_typeof(body) = 'object' AND body->>'method'=method),
    actor text NOT NULL,
    created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    CHECK ((method='llm') = (operation_id IS NOT NULL))
);
CREATE INDEX resume_input_reports_history ON resume_input_reports(draft_id,method,created_at DESC);
CREATE UNIQUE INDEX resume_input_deterministic_once ON resume_input_reports(draft_id) WHERE method='deterministic';
CREATE TRIGGER resume_input_reports_immutable BEFORE UPDATE OR DELETE ON resume_input_reports
    FOR EACH ROW EXECUTE FUNCTION admin_immutable();

CREATE TABLE accepted_resume_inputs (
    version_id uuid PRIMARY KEY REFERENCES resume_versions(version_id),
    draft_id uuid NOT NULL UNIQUE REFERENCES resume_review_drafts(draft_id),
    decision_id uuid NOT NULL UNIQUE,
    review_hash text NOT NULL,
    gate text NOT NULL CHECK (gate IN ('weak', 'pass')),
    report_ids uuid[] NOT NULL,
    acknowledged_weak boolean NOT NULL,
    CHECK (version_id=draft_id AND (gate<>'weak' OR acknowledged_weak))
);
CREATE TRIGGER accepted_resume_inputs_immutable BEFORE UPDATE OR DELETE ON accepted_resume_inputs
    FOR EACH ROW EXECUTE FUNCTION admin_immutable();
