-- Указатели редактора изменяются атомарно, содержание редакций остаётся неизменяемым.
CREATE TABLE settings_workspaces (
    definition_id uuid PRIMARY KEY,
    kind text NOT NULL CHECK (kind IN ('profession', 'profile', 'rule_pack')),
    setting_key text NOT NULL,
    active_revision_id uuid REFERENCES settings_revisions(revision_id),
    latest_revision_id uuid NOT NULL REFERENCES settings_revisions(revision_id),
    UNIQUE (kind, setting_key)
);

CREATE TABLE settings_workspace_entries (
    revision_id uuid PRIMARY KEY REFERENCES settings_revisions(revision_id),
    ordinal bigint GENERATED ALWAYS AS IDENTITY UNIQUE,
    stage text NOT NULL CHECK (stage IN ('draft', 'active'))
);
CREATE TRIGGER settings_workspace_entries_immutable BEFORE UPDATE OR DELETE
    ON settings_workspace_entries FOR EACH ROW EXECUTE FUNCTION admin_immutable();

CREATE TABLE settings_rule_revisions (
    revision_id uuid PRIMARY KEY,
    checksum text NOT NULL
);
CREATE TRIGGER settings_rule_revisions_immutable BEFORE UPDATE OR DELETE
    ON settings_rule_revisions FOR EACH ROW EXECUTE FUNCTION admin_immutable();
