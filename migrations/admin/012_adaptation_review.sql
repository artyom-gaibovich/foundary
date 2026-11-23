-- Отчёт привязан к проверенному ответу конкретной попытки.
CREATE TABLE adaptation_reviews (
    result_id uuid PRIMARY KEY REFERENCES run_results(result_id),
    operation_id uuid NOT NULL REFERENCES run_operations(operation_id),
    body jsonb NOT NULL CHECK (jsonb_typeof(body) = 'object'),
    created_at timestamptz NOT NULL DEFAULT clock_timestamp()
);
CREATE TRIGGER adaptation_reviews_immutable BEFORE UPDATE OR DELETE ON adaptation_reviews
    FOR EACH ROW EXECUTE FUNCTION admin_immutable();

CREATE TABLE adaptation_human_reviews (
    result_id uuid PRIMARY KEY REFERENCES adaptation_reviews(result_id),
    body jsonb NOT NULL CHECK (jsonb_typeof(body) = 'object'),
    created_at timestamptz NOT NULL DEFAULT clock_timestamp()
);
CREATE TRIGGER adaptation_human_reviews_immutable BEFORE UPDATE OR DELETE ON adaptation_human_reviews
    FOR EACH ROW EXECUTE FUNCTION admin_immutable();
