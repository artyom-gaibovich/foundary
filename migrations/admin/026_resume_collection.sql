CREATE TABLE resume_collection_account (
    singleton boolean PRIMARY KEY DEFAULT true CHECK (singleton),
    verified boolean NOT NULL DEFAULT false
);

INSERT INTO resume_collection_account DEFAULT VALUES;

CREATE TABLE resume_collection_jobs (
    job_id uuid PRIMARY KEY,
    revision integer NOT NULL DEFAULT 1,
    name text NOT NULL,
    settings jsonb NOT NULL,
    local_time time NOT NULL,
    timezone text NOT NULL,
    enabled boolean NOT NULL,
    next_at timestamptz,
    CHECK (enabled = (next_at IS NOT NULL))
);

CREATE INDEX resume_collection_due ON resume_collection_jobs (next_at) WHERE enabled;

CREATE TABLE resume_collection_runs (
    run_id uuid PRIMARY KEY,
    job_id uuid REFERENCES resume_collection_jobs,
    name text NOT NULL,
    trigger text NOT NULL CHECK (trigger IN ('scheduled', 'manual', 'once')),
    correlation_id uuid NOT NULL,
    settings jsonb NOT NULL,
    state text NOT NULL DEFAULT 'queued' CHECK (state IN ('queued', 'running', 'succeeded', 'failed', 'stopped')),
    error_code text,
    error_message text,
    search_ids jsonb,
    unavailable_ids jsonb NOT NULL DEFAULT '[]',
    attempts integer NOT NULL DEFAULT 0,
    created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    finished_at timestamptz
);

CREATE UNIQUE INDEX resume_collection_single_active ON resume_collection_runs (job_id)
    WHERE state IN ('queued', 'running');
CREATE INDEX resume_collection_runs_created ON resume_collection_runs (created_at DESC, run_id DESC);
CREATE INDEX resume_collection_job_history ON resume_collection_runs (job_id, created_at DESC);

CREATE TABLE resume_collection_cards (
    run_id uuid NOT NULL REFERENCES resume_collection_runs,
    hh_id text NOT NULL,
    change text NOT NULL CHECK (change IN ('new', 'updated', 'unchanged')),
    PRIMARY KEY (run_id, hh_id)
);

CREATE INDEX resume_collection_card_history ON resume_collection_cards (hh_id, run_id);
