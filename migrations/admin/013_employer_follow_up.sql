CREATE TABLE employer_follow_ups (
    operation_id uuid PRIMARY KEY REFERENCES run_operations(operation_id),
    version_id uuid NOT NULL REFERENCES resume_versions(version_id),
    demand_id uuid NOT NULL REFERENCES demand_snapshots(snapshot_id),
    vacancy_key text NOT NULL,
    request_hash text NOT NULL
);
CREATE INDEX employer_follow_ups_version_idx ON employer_follow_ups(version_id);
CREATE TRIGGER employer_follow_ups_immutable BEFORE UPDATE OR DELETE ON employer_follow_ups
    FOR EACH ROW EXECUTE FUNCTION admin_immutable();

CREATE TABLE employer_letter_revisions (
    operation_id uuid NOT NULL REFERENCES employer_follow_ups(operation_id),
    revision integer NOT NULL CHECK (revision >= 1),
    result_id uuid NOT NULL REFERENCES run_results(result_id),
    body text NOT NULL CHECK (char_length(body) BETWEEN 1 AND 12000),
    created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    PRIMARY KEY (operation_id, revision)
);
CREATE TRIGGER employer_letter_revisions_immutable BEFORE UPDATE OR DELETE ON employer_letter_revisions
    FOR EACH ROW EXECUTE FUNCTION admin_immutable();
