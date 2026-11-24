CREATE TABLE demand_selections (
    selection_id uuid PRIMARY KEY,
    name text NOT NULL CHECK (char_length(btrim(name)) BETWEEN 1 AND 100),
    revision integer NOT NULL CHECK (revision >= 1),
    body jsonb NOT NULL,
    created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    updated_at timestamptz NOT NULL DEFAULT clock_timestamp()
);

CREATE UNIQUE INDEX demand_selections_name_idx ON demand_selections (lower(name));
