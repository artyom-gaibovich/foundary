-- Площадка считает совпадения и видимые резюме отдельно от уникальных карточек запуска.
ALTER TABLE resume_collection_runs
    ADD COLUMN search_total integer,
    ADD COLUMN search_available integer;
