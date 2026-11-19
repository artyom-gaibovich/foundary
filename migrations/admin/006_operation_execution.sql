CREATE TABLE run_operations (
    operation_id uuid PRIMARY KEY,
    snapshot_id uuid NOT NULL UNIQUE REFERENCES run_snapshots(snapshot_id),
    operation_type text NOT NULL,
    request_id uuid NOT NULL,
    input_hash text NOT NULL,
    status text NOT NULL CHECK (status IN ('preparing','queued','running','waiting_decision','cancel_requested','cancelled','failed','succeeded')),
    revision integer NOT NULL DEFAULT 0,
    actor text NOT NULL,
    reason text NOT NULL,
    created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    updated_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    UNIQUE (operation_type, request_id)
);

CREATE TABLE run_stages (
    stage_id uuid PRIMARY KEY,
    operation_id uuid NOT NULL REFERENCES run_operations(operation_id),
    position integer NOT NULL,
    kind text NOT NULL,
    title text NOT NULL,
    input jsonb NOT NULL,
    input_hash text NOT NULL,
    status text NOT NULL CHECK (status IN ('pending','ready','leased','waiting_decision','succeeded','failed','cancelled')),
    review text NOT NULL CHECK (review IN ('none','advance','report','resume')),
    approval_required boolean NOT NULL,
    available_at timestamptz,
    deadline_at timestamptz,
    automatic_attempts integer NOT NULL DEFAULT 0,
    fencing_counter integer NOT NULL DEFAULT 0,
    error_code text,
    result_id uuid,
    decision_id uuid,
    UNIQUE (operation_id, position)
);

CREATE INDEX run_stages_queue ON run_stages(available_at, operation_id) WHERE status = 'ready';
CREATE INDEX run_stages_operation ON run_stages(operation_id, position) WHERE status NOT IN ('succeeded','cancelled');
CREATE TRIGGER run_stage_inputs_immutable
    BEFORE UPDATE OF stage_id,operation_id,position,kind,title,input,input_hash,review,approval_required
    ON run_stages FOR EACH ROW EXECUTE FUNCTION admin_immutable();

CREATE TABLE run_attempts (
    attempt_id uuid PRIMARY KEY,
    stage_id uuid NOT NULL REFERENCES run_stages(stage_id),
    number integer NOT NULL,
    worker_id text NOT NULL,
    lease_token uuid NOT NULL,
    fencing_counter integer NOT NULL,
    status text NOT NULL CHECK (status IN ('leased','running','succeeded','failed','expired','cancelled')),
    leased_at timestamptz NOT NULL,
    started_at timestamptz,
    expires_at timestamptz NOT NULL,
    heartbeat_at timestamptz,
    finished_at timestamptz,
    input_hash text NOT NULL,
    output_checksum text,
    error_code text,
    UNIQUE (stage_id, number)
);

CREATE UNIQUE INDEX run_attempts_active ON run_attempts(stage_id) WHERE status IN ('leased','running');
CREATE INDEX run_attempts_expiry ON run_attempts(expires_at, stage_id) WHERE status IN ('leased','running');

CREATE TABLE run_transitions (
    transition_id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    operation_id uuid NOT NULL REFERENCES run_operations(operation_id),
    stage_id uuid REFERENCES run_stages(stage_id),
    attempt_id uuid REFERENCES run_attempts(attempt_id),
    scope text NOT NULL CHECK (scope IN ('operation','stage','attempt')),
    from_status text,
    to_status text NOT NULL,
    actor text NOT NULL,
    reason text NOT NULL,
    occurred_at timestamptz NOT NULL DEFAULT clock_timestamp()
);
CREATE INDEX run_transitions_history ON run_transitions(operation_id, transition_id);
CREATE TRIGGER run_transitions_immutable BEFORE UPDATE OR DELETE ON run_transitions
    FOR EACH ROW EXECUTE FUNCTION admin_immutable();

CREATE TABLE run_results (
    result_id uuid PRIMARY KEY REFERENCES run_attempts(attempt_id),
    body jsonb NOT NULL,
    checksum text NOT NULL,
    created_at timestamptz NOT NULL DEFAULT clock_timestamp()
);
CREATE TRIGGER run_results_immutable BEFORE UPDATE OR DELETE ON run_results
    FOR EACH ROW EXECUTE FUNCTION admin_immutable();

CREATE TABLE run_decisions (
    decision_id uuid PRIMARY KEY,
    operation_id uuid NOT NULL REFERENCES run_operations(operation_id),
    stage_id uuid NOT NULL REFERENCES run_stages(stage_id),
    request_hash text NOT NULL,
    body jsonb NOT NULL,
    created_at timestamptz NOT NULL DEFAULT clock_timestamp()
);
CREATE TRIGGER run_decisions_immutable BEFORE UPDATE OR DELETE ON run_decisions
    FOR EACH ROW EXECUTE FUNCTION admin_immutable();

ALTER TABLE run_stages ADD FOREIGN KEY (result_id) REFERENCES run_results(result_id);
ALTER TABLE run_stages ADD FOREIGN KEY (decision_id) REFERENCES run_decisions(decision_id);

CREATE TABLE run_acceptance_events (
    decision_id uuid PRIMARY KEY REFERENCES run_decisions(decision_id),
    operation_id uuid NOT NULL REFERENCES run_operations(operation_id),
    request_hash text NOT NULL,
    payload jsonb NOT NULL,
    created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    available_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    deliveries integer NOT NULL DEFAULT 0,
    delivered_at timestamptz,
    version_id uuid,
    error_code text,
    permanent_failure boolean NOT NULL DEFAULT false
);
CREATE INDEX run_acceptance_queue ON run_acceptance_events(available_at) WHERE delivered_at IS NULL AND NOT permanent_failure;
CREATE TRIGGER run_acceptance_payload_immutable
    BEFORE UPDATE OF decision_id,operation_id,request_hash,payload,created_at OR DELETE
    ON run_acceptance_events FOR EACH ROW EXECUTE FUNCTION admin_immutable();

CREATE TABLE resume_acceptance_receipts (
    operation_id uuid NOT NULL,
    decision_id uuid NOT NULL,
    request_hash text NOT NULL,
    version_id uuid NOT NULL UNIQUE REFERENCES resume_versions(version_id),
    PRIMARY KEY (operation_id, decision_id)
);
CREATE TRIGGER resume_acceptance_receipts_immutable BEFORE UPDATE OR DELETE ON resume_acceptance_receipts
    FOR EACH ROW EXECUTE FUNCTION admin_immutable();
