CREATE TABLE vacancy_collection_jobs (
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

CREATE INDEX vacancy_collection_due ON vacancy_collection_jobs (next_at) WHERE enabled;

CREATE TABLE vacancy_collection_runs (
    run_id uuid PRIMARY KEY,
    job_id uuid REFERENCES vacancy_collection_jobs,
    name text NOT NULL,
    trigger text NOT NULL CHECK (trigger IN ('scheduled', 'manual', 'once')),
    correlation_id uuid NOT NULL,
    settings jsonb NOT NULL,
    state text NOT NULL DEFAULT 'queued' CHECK (state IN ('queued', 'running', 'succeeded', 'failed')),
    collection_state text NOT NULL DEFAULT 'queued',
    extraction_state text NOT NULL DEFAULT 'queued',
    error_code text,
    error_message text,
    search_ids jsonb,
    unavailable_ids jsonb NOT NULL DEFAULT '[]',
    directions jsonb,
    attempts integer NOT NULL DEFAULT 0,
    created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    finished_at timestamptz
);

CREATE UNIQUE INDEX vacancy_collection_single_active ON vacancy_collection_runs (job_id)
    WHERE state IN ('queued', 'running');
CREATE INDEX vacancy_collection_runs_created ON vacancy_collection_runs (created_at DESC);
CREATE INDEX vacancy_collection_job_history ON vacancy_collection_runs (job_id, created_at DESC);

CREATE TABLE vacancy_collection_keys (
    hh_id text PRIMARY KEY,
    card_id bigint NOT NULL UNIQUE CHECK (card_id BETWEEN 1 AND 4294967295)
);

CREATE TABLE vacancy_collection_cards (
    run_id uuid NOT NULL REFERENCES vacancy_collection_runs,
    hh_id text NOT NULL REFERENCES vacancy_collection_keys,
    card jsonb NOT NULL,
    change text NOT NULL CHECK (change IN ('new', 'updated', 'unchanged')),
    stored boolean NOT NULL DEFAULT false,
    PRIMARY KEY (run_id, hh_id)
);

CREATE TABLE vacancy_extraction_cache (
    digest text PRIMARY KEY,
    result jsonb NOT NULL
);

CREATE TABLE vacancy_collection_extractions (
    run_id uuid NOT NULL,
    hh_id text NOT NULL,
    selection_id uuid NOT NULL,
    digest text NOT NULL,
    state text NOT NULL DEFAULT 'queued' CHECK (state IN ('queued', 'succeeded', 'failed')),
    error_code text,
    error_message text,
    PRIMARY KEY (run_id, hh_id, selection_id),
    FOREIGN KEY (run_id, hh_id) REFERENCES vacancy_collection_cards
);
