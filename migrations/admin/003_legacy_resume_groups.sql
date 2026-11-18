-- Идентичность кандидата, логического резюме и принятой версии различается.
CREATE TABLE legacy_resume_groups (
    source_group text PRIMARY KEY,
    resume_id uuid NOT NULL UNIQUE
);
CREATE TRIGGER legacy_groups_immutable BEFORE UPDATE OR DELETE ON legacy_resume_groups FOR EACH ROW EXECUTE FUNCTION admin_immutable();
