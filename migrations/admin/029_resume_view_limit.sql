-- Дневной лимит просмотров действует на все задания работодателя.
ALTER TABLE resume_collection_account ADD COLUMN resume_at timestamptz;
