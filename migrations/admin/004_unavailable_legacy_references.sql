-- Только явно согласованные исходно недоступные ссылки; никаких фиктивных версий.
CREATE TABLE legacy_unavailable_references (
    source_table text NOT NULL,
    source_key text NOT NULL,
    field text NOT NULL,
    source_version_label text NOT NULL,
    status text NOT NULL CHECK (status = 'unavailable'),
    reason text NOT NULL CHECK (reason = 'source_version_missing'),
    source_hash text NOT NULL,
    approval_hash text NOT NULL,
    PRIMARY KEY (source_table, source_key, field),
    FOREIGN KEY (source_table, source_key) REFERENCES legacy_rows(source_table, source_key)
);
CREATE TRIGGER unavailable_refs_immutable BEFORE UPDATE OR DELETE ON legacy_unavailable_references FOR EACH ROW EXECUTE FUNCTION admin_immutable();
