CREATE SEQUENCE demand_extraction_prompt_id AS bigint MINVALUE 1 MAXVALUE 4294967295 START WITH 2147483648;

CREATE TABLE demand_extraction_prompts (
    id bigint PRIMARY KEY CHECK (id BETWEEN 1 AND 4294967295),
    name text,
    model text,
    prompt_text text NOT NULL,
    created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    revision uuid NOT NULL,
    deleted boolean NOT NULL DEFAULT false
);
