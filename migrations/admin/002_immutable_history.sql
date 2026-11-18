-- Принятое содержание и происхождение защищены также от прямой SQL-правки.
CREATE FUNCTION admin_immutable() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    RAISE EXCEPTION 'immutable history: append a new revision';
END;
$$;
CREATE TRIGGER settings_immutable BEFORE UPDATE OR DELETE ON settings_revisions FOR EACH ROW EXECUTE FUNCTION admin_immutable();
CREATE TRIGGER versions_immutable BEFORE UPDATE OR DELETE ON resume_versions FOR EACH ROW EXECUTE FUNCTION admin_immutable();
CREATE TRIGGER snapshots_immutable BEFORE UPDATE OR DELETE ON run_snapshots FOR EACH ROW EXECUTE FUNCTION admin_immutable();
CREATE TRIGGER artifacts_immutable BEFORE UPDATE OR DELETE ON run_artifacts FOR EACH ROW EXECUTE FUNCTION admin_immutable();
CREATE TRIGGER file_metadata_immutable BEFORE UPDATE OR DELETE ON file_artifacts FOR EACH ROW EXECUTE FUNCTION admin_immutable();
CREATE TRIGGER legacy_rows_immutable BEFORE UPDATE OR DELETE ON legacy_rows FOR EACH ROW EXECUTE FUNCTION admin_immutable();
CREATE TRIGGER legacy_documents_immutable BEFORE UPDATE OR DELETE ON legacy_documents FOR EACH ROW EXECUTE FUNCTION admin_immutable();
