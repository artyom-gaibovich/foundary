CREATE TABLE vacancy_match_subscriptions (
    id uuid PRIMARY KEY,
    version_id uuid NOT NULL REFERENCES resume_versions,
    selection_id uuid NOT NULL REFERENCES demand_selections,
    connection_id uuid NOT NULL REFERENCES model_connections,
    name text NOT NULL,
    goal text NOT NULL,
    required_terms text[] NOT NULL,
    enabled boolean NOT NULL,
    active_since timestamptz NOT NULL DEFAULT clock_timestamp(),
    revision integer NOT NULL DEFAULT 1
);

CREATE TABLE vacancy_match_runs (
    run_id uuid PRIMARY KEY REFERENCES vacancy_collection_runs,
    ready_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    planned boolean NOT NULL DEFAULT false
);

CREATE FUNCTION queue_vacancy_match_run() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    IF NEW.state IN ('succeeded', 'failed') AND NEW.collection_state = 'succeeded' THEN
        INSERT INTO vacancy_match_runs(run_id) VALUES (NEW.run_id) ON CONFLICT DO NOTHING;
    END IF;
    RETURN NEW;
END;
$$;

CREATE TRIGGER vacancy_match_run_ready
    AFTER UPDATE OF state ON vacancy_collection_runs
    FOR EACH ROW EXECUTE FUNCTION queue_vacancy_match_run();

CREATE TABLE vacancy_match_jobs (
    id uuid PRIMARY KEY,
    run_id uuid NOT NULL REFERENCES vacancy_match_runs,
    subscription_id uuid NOT NULL REFERENCES vacancy_match_subscriptions,
    subscription_revision integer NOT NULL,
    hh_id text NOT NULL,
    digest text NOT NULL,
    rank integer NOT NULL,
    expires_at timestamptz,
    available_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    input jsonb NOT NULL,
    state text NOT NULL DEFAULT 'pending' CHECK (state IN ('pending', 'done', 'failed')),
    error_code text,
    UNIQUE (subscription_id, subscription_revision, digest)
);

CREATE INDEX vacancy_match_jobs_pending ON vacancy_match_jobs (rank DESC, id) WHERE state = 'pending';

CREATE TABLE vacancy_match_attempts (
    id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    job_id uuid NOT NULL REFERENCES vacancy_match_jobs,
    subscription_id uuid NOT NULL REFERENCES vacancy_match_subscriptions,
    day date NOT NULL
);
CREATE INDEX vacancy_match_attempts_day ON vacancy_match_attempts(day, subscription_id);

CREATE TABLE vacancy_match_results (
    digest text PRIMARY KEY,
    body jsonb NOT NULL
);

CREATE TABLE vacancy_match_feed (
    hh_id text PRIMARY KEY,
    card jsonb NOT NULL,
    run_id uuid NOT NULL REFERENCES vacancy_match_runs,
    created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    updated_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    skipped boolean NOT NULL DEFAULT false
);

CREATE TABLE vacancy_match_recommendations (
    hh_id text NOT NULL REFERENCES vacancy_match_feed,
    subscription_id uuid NOT NULL REFERENCES vacancy_match_subscriptions,
    version_id uuid NOT NULL REFERENCES resume_versions,
    name text NOT NULL,
    body jsonb NOT NULL,
    observed_at timestamptz NOT NULL,
    PRIMARY KEY (hh_id, subscription_id)
);

CREATE TABLE vacancy_push_devices (
    id uuid PRIMARY KEY,
    endpoint text UNIQUE NOT NULL,
    keys jsonb NOT NULL
);

CREATE TABLE vacancy_push_deliveries (
    hh_id text NOT NULL REFERENCES vacancy_match_feed,
    device_id uuid NOT NULL REFERENCES vacancy_push_devices ON DELETE CASCADE,
    attempts integer NOT NULL DEFAULT 0,
    due_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    done boolean NOT NULL DEFAULT false,
    PRIMARY KEY (hh_id, device_id)
);
