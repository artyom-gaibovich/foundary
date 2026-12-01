CREATE SEQUENCE vacancy_extraction_publication_order;

ALTER TABLE vacancy_collection_extractions ADD COLUMN publication_order bigint NOT NULL
    DEFAULT nextval('vacancy_extraction_publication_order');

CREATE TABLE vacancy_extraction_runs (
    run_id uuid PRIMARY KEY,
    workspace_id uuid NOT NULL REFERENCES demand_workspaces,
    workspace_revision integer NOT NULL,
    request_digest text NOT NULL,
    correlation_id uuid NOT NULL,
    prompt jsonb NOT NULL,
    connection jsonb NOT NULL,
    state text NOT NULL DEFAULT 'queued' CHECK (state IN ('queued', 'running', 'succeeded', 'failed')),
    attempts integer NOT NULL DEFAULT 0,
    error_code text,
    error_message text,
    created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    finished_at timestamptz
);

CREATE INDEX vacancy_extraction_run_history ON vacancy_extraction_runs (workspace_id, created_at DESC, run_id DESC);
CREATE INDEX vacancy_extraction_run_queue ON vacancy_extraction_runs (created_at, run_id)
    WHERE state IN ('queued', 'running');

CREATE TABLE vacancy_extraction_items (
    run_id uuid NOT NULL REFERENCES vacancy_extraction_runs,
    card_id bigint NOT NULL CHECK (card_id BETWEEN 1 AND 4294967295),
    card jsonb NOT NULL,
    digest text NOT NULL,
    publication_order bigint NOT NULL DEFAULT nextval('vacancy_extraction_publication_order'),
    state text NOT NULL DEFAULT 'queued' CHECK (state IN ('queued', 'succeeded', 'failed', 'superseded')),
    error_code text,
    error_message text,
    PRIMARY KEY (run_id, card_id)
);
