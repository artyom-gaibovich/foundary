CREATE TABLE resume_workspace_roots (
    resume_id uuid PRIMARY KEY,
    archived_at timestamptz,
    changed_at timestamptz
);

CREATE TABLE resume_workspace_versions (
    version_id uuid PRIMARY KEY REFERENCES resume_versions ON DELETE CASCADE,
    root_id uuid NOT NULL REFERENCES resume_workspace_roots,
    kind text NOT NULL CHECK (kind IN ('source', 'niche', 'point', 'unknown')),
    target_key text NOT NULL,
    target_label text NOT NULL,
    input_version_id uuid REFERENCES resume_versions,
    missing_links text[] NOT NULL DEFAULT '{}',
    archived_at timestamptz,
    changed_at timestamptz
);
CREATE INDEX resume_workspace_group_idx ON resume_workspace_versions(root_id, kind, target_key);
CREATE INDEX resume_workspace_input_idx ON resume_workspace_versions(input_version_id);

-- Идентификаторы удалённых документов нельзя занять повторно.
CREATE TABLE deleted_resume_versions (version_id uuid PRIMARY KEY);

CREATE FUNCTION resume_workspace_target(snapshot jsonb)
RETURNS TABLE(kind text, target_key text, target_label text)
LANGUAGE sql IMMUTABLE AS $$
    SELECT CASE WHEN mode = 'niche' THEN 'niche' WHEN mode = 'point' THEN 'point' ELSE 'unknown' END,
        CASE WHEN mode = 'niche' THEN snapshot#>>'{definition,definition_id}'
             WHEN mode = 'point' AND vacancy->>'source' IN ('url', 'clickhouse')
                  AND vacancy->>'vacancy_id' ~ '^[0-9]+$'
                 THEN 'hh:' || (vacancy->>'vacancy_id')::numeric::text
             WHEN mode = 'point' AND vacancy->>'source' = 'text'
                 THEN 'text:' || encode(sha256(convert_to(vacancy#>>'{fields,description}', 'UTF8')), 'hex')
        END,
        CASE WHEN mode = 'niche' THEN snapshot#>>'{definition,label}'
             WHEN mode = 'point' THEN coalesce(
                 nullif(concat_ws(' · ', nullif(vacancy->>'title',''), nullif(vacancy->>'employer','')), ''),
                 CASE WHEN vacancy->>'source' = 'text' THEN left(vacancy#>>'{fields,description}', 90)
                      WHEN vacancy->>'vacancy_id' IS NOT NULL THEN 'Вакансия ' || (vacancy->>'vacancy_id') END)
        END
    FROM (SELECT snapshot#>>'{demand,mode}' AS mode, snapshot#>'{demand,vacancies,0}' AS vacancy) demand
$$;

INSERT INTO resume_workspace_roots(resume_id)
SELECT resume_id FROM resume_versions
UNION
SELECT version_id FROM resume_versions;

WITH RECURSIVE recorded AS (
    SELECT v.*, s.body AS snapshot,
        coalesce(s.body#>>'{adaptation,workspace,input_version_id}',
                 s.body#>>'{adaptation,selection,source_version_id}',
                 s.body#>>'{source_document,version_id}', v.parent_version_id::text) AS input_id,
        lower(coalesce(l.canonical_body#>>'{entities,0,values,variant}', '')) AS legacy_variant
    FROM resume_versions v
    LEFT JOIN legacy_documents l USING (version_id)
    LEFT JOIN resume_acceptance_receipts a USING (version_id)
    LEFT JOIN run_acceptance_events e ON e.version_id=v.version_id
    LEFT JOIN run_snapshots s ON s.operation_id=coalesce(a.operation_id,e.operation_id)
), classified AS (
    SELECT r.*, t.kind AS target_kind, t.target_key AS goal_key, t.target_label AS goal_label,
        CASE WHEN r.snapshot ? 'adaptation' THEN 'adaptation'
             WHEN r.legacy_variant NOT IN ('', 'base', 'source', 'original') THEN 'unresolved'
             ELSE 'source' END AS category
    FROM recorded r CROSS JOIN LATERAL resume_workspace_target(r.snapshot) t
), lineage AS (
    SELECT version_id, resume_id AS root_id FROM classified WHERE category='source'
    UNION
    SELECT c.version_id, p.root_id
    FROM classified c JOIN lineage p ON p.version_id::text=c.input_id WHERE c.category='adaptation'
)
INSERT INTO resume_workspace_versions(version_id, root_id, kind, target_key, target_label, input_version_id, missing_links)
SELECT c.version_id, coalesce(l.root_id, c.version_id),
    CASE WHEN c.category='source' THEN 'source' WHEN c.goal_key IS NOT NULL THEN c.target_kind ELSE 'unknown' END,
    CASE WHEN c.category='source' THEN '' ELSE coalesce(c.goal_key,'') END,
    CASE WHEN c.category='source' THEN 'Исходник' ELSE coalesce(c.goal_label,'Цель не определена') END,
    i.version_id,
    array_remove(ARRAY[
        CASE WHEN c.category<>'source' AND l.root_id IS NULL THEN 'root' END,
        CASE WHEN c.category<>'source' AND i.version_id IS NULL THEN 'input' END,
        CASE WHEN c.category<>'source' AND c.goal_key IS NULL THEN 'target' END
    ], NULL)
FROM classified c LEFT JOIN lineage l USING (version_id)
LEFT JOIN resume_versions i ON i.version_id::text=c.input_id AND i.version_id<>c.version_id;

DELETE FROM resume_workspace_roots r WHERE NOT EXISTS (
    SELECT 1 FROM resume_workspace_versions w WHERE w.root_id=r.resume_id
);

CREATE FUNCTION register_resume_workspace_version() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    IF EXISTS (SELECT 1 FROM deleted_resume_versions WHERE version_id=NEW.version_id) THEN
        RAISE foreign_key_violation USING MESSAGE='deleted resume version';
    END IF;
    INSERT INTO resume_workspace_roots(resume_id) VALUES (NEW.resume_id) ON CONFLICT DO NOTHING;
    PERFORM 1 FROM resume_workspace_roots WHERE resume_id=NEW.resume_id FOR KEY SHARE;
    INSERT INTO resume_workspace_versions(version_id,root_id,kind,target_key,target_label,input_version_id)
    VALUES (NEW.version_id,NEW.resume_id,'source','','Исходник',NEW.parent_version_id);
    RETURN NEW;
END;
$$;
CREATE TRIGGER register_resume_workspace_version AFTER INSERT ON resume_versions
    FOR EACH ROW EXECUTE FUNCTION register_resume_workspace_version();

CREATE FUNCTION link_legacy_workspace_version() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    IF lower(coalesce(NEW.canonical_body#>>'{entities,0,values,variant}', ''))
        NOT IN ('', 'base', 'source', 'original') THEN
        INSERT INTO resume_workspace_roots(resume_id) VALUES (NEW.version_id) ON CONFLICT DO NOTHING;
        UPDATE resume_workspace_versions SET root_id=NEW.version_id, kind='unknown', target_label='Цель не определена',
            missing_links=ARRAY['root','input','target'] WHERE version_id=NEW.version_id;
        DELETE FROM resume_workspace_roots r USING resume_versions v
        WHERE v.version_id=NEW.version_id AND r.resume_id=v.resume_id
          AND NOT EXISTS (SELECT 1 FROM resume_workspace_versions w WHERE w.root_id=r.resume_id);
    END IF;
    RETURN NEW;
END;
$$;
CREATE TRIGGER link_legacy_workspace_version AFTER INSERT ON legacy_documents
    FOR EACH ROW EXECUTE FUNCTION link_legacy_workspace_version();

CREATE FUNCTION link_adapted_workspace_version() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE
    snapshot jsonb;
    source_id uuid;
    origin_id uuid;
    old_root uuid;
    goal record;
BEGIN
    SELECT body INTO snapshot FROM run_snapshots WHERE operation_id=NEW.operation_id;
    IF NOT coalesce(snapshot ? 'adaptation', false) THEN RETURN NEW; END IF;
    source_id := coalesce(snapshot#>>'{adaptation,workspace,input_version_id}',
                          snapshot#>>'{adaptation,selection,source_version_id}',
                          snapshot#>>'{source_document,version_id}')::uuid;
    SELECT root_id INTO origin_id FROM resume_workspace_versions WHERE version_id=source_id;
    SELECT root_id INTO old_root FROM resume_workspace_versions WHERE version_id=NEW.version_id;
    SELECT * INTO goal FROM resume_workspace_target(snapshot);
    IF snapshot#>>'{adaptation,workspace,target_key}' IS NOT NULL THEN
        goal.target_key := snapshot#>>'{adaptation,workspace,target_key}';
        goal.target_label := snapshot#>>'{adaptation,workspace,target_label}';
        goal.kind := snapshot#>>'{adaptation,workspace,kind}';
    END IF;
    UPDATE resume_workspace_versions SET
        root_id=coalesce(origin_id,old_root),
        kind=CASE WHEN goal.target_key IS NULL THEN 'unknown' ELSE goal.kind END,
        target_key=coalesce(goal.target_key,''), target_label=coalesce(goal.target_label,'Цель не определена'),
        input_version_id=CASE WHEN origin_id IS NOT NULL THEN source_id END,
        missing_links=array_remove(ARRAY[
            CASE WHEN origin_id IS NULL THEN 'root' END, CASE WHEN origin_id IS NULL THEN 'input' END,
            CASE WHEN goal.target_key IS NULL THEN 'target' END
        ],NULL)
    WHERE version_id=NEW.version_id;
    IF origin_id IS NOT NULL AND origin_id<>old_root THEN
        DELETE FROM resume_workspace_roots WHERE resume_id=old_root
            AND NOT EXISTS (SELECT 1 FROM resume_workspace_versions WHERE root_id=old_root);
    END IF;
    RETURN NEW;
END;
$$;
CREATE TRIGGER link_adapted_workspace_version AFTER INSERT ON resume_acceptance_receipts
    FOR EACH ROW EXECUTE FUNCTION link_adapted_workspace_version();

-- Хранимый UUID может находиться внутри снимка или результата без внешнего ключа.
CREATE FUNCTION resume_document_mentions(value jsonb, version_id uuid) RETURNS boolean
LANGUAGE sql IMMUTABLE STRICT AS $$
    SELECT jsonb_path_exists(value, 'strict $.** ? (@.type() == "string" && @ == $id)',
                            jsonb_build_object('id',version_id::text))
$$;

CREATE FUNCTION protect_embedded_resume_versions() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE
    payload jsonb := to_jsonb(NEW)->TG_ARGV[0];
    refs uuid[];
BEGIN
    SELECT array_agg(DISTINCT (j #>> '{}')::uuid) INTO refs
    FROM jsonb_path_query(payload, 'strict $.** ? (@.type() == "string")') j
    WHERE (j #>> '{}') ~* '^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$';
    PERFORM version_id FROM resume_versions WHERE version_id=ANY(refs)
        ORDER BY version_id FOR KEY SHARE;
    IF EXISTS (SELECT 1 FROM deleted_resume_versions WHERE version_id=ANY(refs)) THEN
        RAISE foreign_key_violation USING MESSAGE='reference to deleted resume version';
    END IF;
    RETURN NEW;
END;
$$;

CREATE TRIGGER resume_snapshot_references BEFORE INSERT ON run_snapshots
    FOR EACH ROW EXECUTE FUNCTION protect_embedded_resume_versions('body');
CREATE TRIGGER resume_stage_references BEFORE INSERT ON run_stages
    FOR EACH ROW EXECUTE FUNCTION protect_embedded_resume_versions('input');
CREATE TRIGGER resume_result_references BEFORE INSERT ON run_results
    FOR EACH ROW EXECUTE FUNCTION protect_embedded_resume_versions('body');
CREATE TRIGGER resume_run_artifact_references BEFORE INSERT ON run_artifacts
    FOR EACH ROW EXECUTE FUNCTION protect_embedded_resume_versions('body');
CREATE TRIGGER resume_decision_references BEFORE INSERT ON run_decisions
    FOR EACH ROW EXECUTE FUNCTION protect_embedded_resume_versions('body');
CREATE TRIGGER resume_acceptance_references BEFORE INSERT ON run_acceptance_events
    FOR EACH ROW EXECUTE FUNCTION protect_embedded_resume_versions('payload');
CREATE TRIGGER resume_file_references BEFORE INSERT ON file_artifacts
    FOR EACH ROW EXECUTE FUNCTION protect_embedded_resume_versions('provenance');
CREATE TRIGGER resume_document_references BEFORE INSERT ON resume_versions
    FOR EACH ROW EXECUTE FUNCTION protect_embedded_resume_versions('body');

CREATE FUNCTION guard_resume_history() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    IF TG_OP='DELETE' AND current_setting('foundary.resume_workspace_delete', true)='on'
       AND EXISTS (SELECT 1 FROM deleted_resume_versions WHERE version_id=OLD.version_id) THEN
        RETURN OLD;
    END IF;
    RAISE EXCEPTION 'immutable history: append a new revision';
END;
$$;
DROP TRIGGER versions_immutable ON resume_versions;
CREATE TRIGGER versions_immutable BEFORE UPDATE OR DELETE ON resume_versions
    FOR EACH ROW EXECUTE FUNCTION guard_resume_history();
DROP TRIGGER accepted_resume_inputs_immutable ON accepted_resume_inputs;
CREATE TRIGGER accepted_resume_inputs_immutable BEFORE UPDATE OR DELETE ON accepted_resume_inputs
    FOR EACH ROW EXECUTE FUNCTION guard_resume_history();

CREATE VIEW resume_workspace_documents AS
SELECT w.*, v.resume_id, v.accepted_at, v.candidate_id,
       w.archived_at IS NOT NULL OR r.archived_at IS NOT NULL AS archived,
       coalesce(nullif(f.provenance->>'target',''),
                nullif(person.values->>'desired_title',''), nullif(person.values->>'target_role',''),
                nullif(person.values->>'full_name',''), nullif(person.values->>'name',''),
                nullif(f.provenance->>'candidate_label',''), 'Резюме') AS title,
       coalesce(s.body#>>'{structure,definition_id}', s.body->>'definition_id', s.definition_id::text) AS direction_id,
       coalesce(s.body#>>'{structure,label}', s.body->>'label', 'Направление не задано') AS direction,
       greatest(v.accepted_at,w.changed_at,r.changed_at) AS updated_at
FROM resume_workspace_versions w JOIN resume_versions v USING (version_id)
JOIN resume_workspace_roots r ON r.resume_id=w.root_id
JOIN settings_revisions s ON s.revision_id=v.structure_revision_id
LEFT JOIN resume_review_drafts d ON d.draft_id=v.version_id
LEFT JOIN file_artifacts f ON f.artifact_id=d.source_artifact_id
LEFT JOIN LATERAL (
    SELECT e->'values' AS values FROM jsonb_array_elements(v.body->'entities') e
    WHERE e->>'type' IN ('person','resume') LIMIT 1
) person ON true;


CREATE FUNCTION guard_resume_draft_history() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    IF TG_OP='DELETE' AND current_setting('foundary.resume_workspace_delete', true)='on'
       AND EXISTS (SELECT 1 FROM deleted_resume_versions WHERE version_id=OLD.draft_id) THEN
        RETURN OLD;
    END IF;
    RAISE EXCEPTION 'immutable history: append a new revision';
END;
$$;
DROP TRIGGER resume_review_drafts_immutable ON resume_review_drafts;
CREATE TRIGGER resume_review_drafts_immutable BEFORE UPDATE OR DELETE ON resume_review_drafts
    FOR EACH ROW EXECUTE FUNCTION guard_resume_draft_history();
DROP TRIGGER resume_input_reports_immutable ON resume_input_reports;
CREATE TRIGGER resume_input_reports_immutable BEFORE UPDATE OR DELETE ON resume_input_reports
    FOR EACH ROW EXECUTE FUNCTION guard_resume_draft_history();
