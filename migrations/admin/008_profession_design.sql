CREATE TABLE profession_design_sessions (
    session_id uuid PRIMARY KEY,
    definition_id uuid NOT NULL,
    title text NOT NULL CHECK (length(btrim(title)) BETWEEN 1 AND 200),
    created_at timestamptz NOT NULL DEFAULT clock_timestamp()
);

CREATE INDEX profession_design_sessions_definition ON profession_design_sessions(definition_id);

CREATE TABLE profession_design_messages (
    message_id uuid PRIMARY KEY,
    session_id uuid NOT NULL REFERENCES profession_design_sessions(session_id),
    position bigint GENERATED ALWAYS AS IDENTITY UNIQUE,
    text text NOT NULL CHECK (length(btrim(text)) BETWEEN 1 AND 20000),
    created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    operation_id uuid UNIQUE REFERENCES run_operations(operation_id)
);

CREATE INDEX profession_design_messages_session ON profession_design_messages(session_id, position);

CREATE TABLE profession_design_proposals (
    result_id uuid PRIMARY KEY REFERENCES run_results(result_id),
    operation_id uuid UNIQUE NOT NULL REFERENCES profession_design_messages(operation_id),
    expected_revision_id uuid,
    changes jsonb NOT NULL CHECK (jsonb_typeof(changes) = 'object')
);
