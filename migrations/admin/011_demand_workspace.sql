CREATE TABLE demand_workspaces (
    workspace_id uuid PRIMARY KEY,
    revision integer NOT NULL CHECK (revision > 0),
    body jsonb NOT NULL,
    updated_at timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE demand_snapshots (
    snapshot_id uuid PRIMARY KEY,
    workspace_id uuid NOT NULL REFERENCES demand_workspaces(workspace_id),
    revision integer NOT NULL,
    body jsonb NOT NULL,
    checksum text NOT NULL CHECK (checksum ~ '^[0-9a-f]{64}$'),
    created_at timestamptz NOT NULL DEFAULT now(),
    UNIQUE (workspace_id, revision)
);

CREATE TRIGGER demand_snapshots_immutable BEFORE UPDATE OR DELETE ON demand_snapshots
    FOR EACH ROW EXECUTE FUNCTION admin_immutable();
