-- Прикладная схема отдельно от ClickHouse; все даты сохраняются в UTC.
CREATE TABLE admin_runtime (
    singleton boolean PRIMARY KEY DEFAULT true CHECK (singleton),
    backend text NOT NULL CHECK (backend IN ('pending', 'postgres')),
    report_hash text,
    switched_at timestamptz
);
INSERT INTO admin_runtime(singleton, backend) VALUES (true, 'pending');

CREATE TABLE settings_revisions (
    revision_id uuid PRIMARY KEY,
    definition_id uuid NOT NULL,
    kind text NOT NULL,
    body jsonb NOT NULL CHECK (jsonb_typeof(body) = 'object'),
    checksum text NOT NULL,
    actor text NOT NULL,
    reason text NOT NULL,
    created_at timestamptz NOT NULL DEFAULT now(),
    restored_from uuid REFERENCES settings_revisions(revision_id)
);
CREATE INDEX settings_definition_history ON settings_revisions(definition_id, created_at);

CREATE TABLE resume_versions (
    version_id uuid PRIMARY KEY,
    resume_id uuid NOT NULL,
    candidate_id uuid NOT NULL,
    structure_revision_id uuid NOT NULL REFERENCES settings_revisions(revision_id),
    parent_version_id uuid REFERENCES resume_versions(version_id),
    body jsonb NOT NULL CHECK (jsonb_typeof(body) = 'object'),
    checksum text NOT NULL,
    actor text NOT NULL,
    reason text NOT NULL,
    accepted_at timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX resume_version_history ON resume_versions(resume_id, accepted_at);

CREATE TABLE run_snapshots (
    snapshot_id uuid PRIMARY KEY,
    operation_id uuid NOT NULL UNIQUE,
    body jsonb NOT NULL,
    checksum text NOT NULL,
    actor text NOT NULL,
    reason text NOT NULL,
    created_at timestamptz NOT NULL DEFAULT now()
);
CREATE TABLE run_artifacts (
    artifact_id uuid PRIMARY KEY,
    snapshot_id uuid NOT NULL REFERENCES run_snapshots(snapshot_id),
    kind text NOT NULL,
    body jsonb NOT NULL,
    checksum text NOT NULL,
    actor text NOT NULL,
    reason text NOT NULL,
    created_at timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX run_artifact_index ON run_artifacts(snapshot_id, created_at);

CREATE TABLE file_artifacts (
    artifact_id uuid PRIMARY KEY,
    relative_path text NOT NULL UNIQUE,
    original_name text NOT NULL,
    media_type text NOT NULL,
    byte_size bigint NOT NULL CHECK (byte_size >= 0),
    checksum text NOT NULL,
    provenance jsonb NOT NULL,
    version_id uuid REFERENCES resume_versions(version_id),
    snapshot_id uuid REFERENCES run_snapshots(snapshot_id),
    created_at timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE legacy_rows (
    source_table text NOT NULL,
    source_key text NOT NULL,
    target_id uuid NOT NULL UNIQUE,
    source_body jsonb NOT NULL,
    checksum text NOT NULL,
    PRIMARY KEY (source_table, source_key)
);
CREATE TABLE legacy_links (
    source_table text NOT NULL,
    source_key text NOT NULL,
    field text NOT NULL,
    target_table text NOT NULL,
    target_key text NOT NULL,
    PRIMARY KEY (source_table, source_key, field),
    FOREIGN KEY (source_table, source_key) REFERENCES legacy_rows(source_table, source_key),
    FOREIGN KEY (target_table, target_key) REFERENCES legacy_rows(source_table, source_key)
);
CREATE TABLE legacy_documents (
    source_table text NOT NULL,
    source_key text NOT NULL,
    version_id uuid NOT NULL UNIQUE REFERENCES resume_versions(version_id),
    canonical_body jsonb NOT NULL,
    PRIMARY KEY (source_table, source_key),
    FOREIGN KEY (source_table, source_key) REFERENCES legacy_rows(source_table, source_key)
);
