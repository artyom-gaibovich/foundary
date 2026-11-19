CREATE TABLE model_connections (
    connection_id uuid PRIMARY KEY,
    revision_id uuid NOT NULL UNIQUE,
    name text NOT NULL,
    adapter_type text NOT NULL CHECK (adapter_type IN ('openai_compatible_chat', 'codex_host_runner')),
    model text NOT NULL,
    endpoint text,
    check_code text,
    checked_at timestamptz,
    updated_at timestamptz NOT NULL DEFAULT clock_timestamp()
);

CREATE TABLE model_credentials (
    connection_id uuid PRIMARY KEY REFERENCES model_connections(connection_id) ON DELETE CASCADE,
    credential_revision uuid NOT NULL,
    endpoint text NOT NULL,
    nonce bytea NOT NULL,
    ciphertext bytea NOT NULL,
    mask text NOT NULL,
    updated_at timestamptz NOT NULL DEFAULT clock_timestamp()
);

CREATE TABLE codex_runner_presence (
    worker_id uuid PRIMARY KEY,
    state text NOT NULL CHECK (state IN ('ready', 'cli_missing', 'unauthorized', 'isolation_unavailable')),
    models text[] NOT NULL,
    seen_at timestamptz NOT NULL DEFAULT clock_timestamp()
);

ALTER TABLE run_snapshots ADD COLUMN managed_executor boolean NOT NULL DEFAULT false;
