CREATE TABLE hh_publications (
    plan_id uuid PRIMARY KEY,
    resume_id uuid NOT NULL,
    version_id uuid NOT NULL REFERENCES resume_versions(version_id),
    target text NOT NULL,
    fingerprint text NOT NULL CHECK (fingerprint ~ '^[0-9a-f]{64}$'),
    body jsonb NOT NULL CHECK (jsonb_typeof(body) = 'object'),
    status text NOT NULL DEFAULT 'draft'
        CHECK (status IN ('draft','superseded','cancelled','sending','unknown','succeeded','failed')),
    content_confirmation text,
    visibility_confirmation text,
    result jsonb,
    created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    updated_at timestamptz NOT NULL DEFAULT clock_timestamp()
);
CREATE INDEX hh_publication_history_idx ON hh_publications(version_id, created_at DESC);
CREATE UNIQUE INDEX hh_publication_active_draft ON hh_publications(resume_id) WHERE status='draft';
CREATE UNIQUE INDEX hh_publication_pending_result ON hh_publications(target) WHERE status IN ('sending','unknown');
