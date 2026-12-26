-- Исходные версии резюме работодателя отделены от собственных резюме соискателя.
CREATE TABLE collected_resumes (
    hh_id text PRIMARY KEY,
    first_seen timestamptz NOT NULL DEFAULT clock_timestamp(),
    last_seen timestamptz NOT NULL DEFAULT clock_timestamp(),
    available boolean NOT NULL DEFAULT true,
    current_version integer NOT NULL CHECK (current_version > 0),
    updated_at timestamptz,
    published_at timestamptz
);

CREATE TABLE collected_resume_versions (
    hh_id text NOT NULL REFERENCES collected_resumes,
    version integer NOT NULL,
    run_id uuid NOT NULL REFERENCES resume_collection_runs,
    collected_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    updated_at timestamptz,
    published_at timestamptz,
    complete boolean NOT NULL,
    resume jsonb NOT NULL,
    experience_months integer,
    search_text text NOT NULL,
    PRIMARY KEY (hh_id, version)
);

ALTER TABLE collected_resumes ADD FOREIGN KEY (hh_id, current_version)
    REFERENCES collected_resume_versions (hh_id, version) DEFERRABLE INITIALLY DEFERRED;
CREATE INDEX collected_resumes_updated ON collected_resumes (updated_at DESC NULLS LAST, hh_id);
CREATE INDEX collected_resumes_seen ON collected_resumes (last_seen DESC, hh_id);

CREATE TABLE collected_resume_selections (
    selection_id uuid PRIMARY KEY,
    name text NOT NULL,
    kind text NOT NULL CHECK (kind IN ('manual', 'dynamic')),
    revision integer NOT NULL DEFAULT 1,
    filters jsonb NOT NULL DEFAULT '{}'
);
CREATE UNIQUE INDEX collected_resume_selection_name ON collected_resume_selections (lower(name));

CREATE TABLE collected_resume_members (
    selection_id uuid NOT NULL REFERENCES collected_resume_selections ON DELETE CASCADE,
    hh_id text NOT NULL REFERENCES collected_resumes,
    PRIMARY KEY (selection_id, hh_id)
);
