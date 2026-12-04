"""Каталог промптов извлечения и отметки удаления исторических записей."""

from psycopg.errors import SequenceGeneratorLimitExceeded

from foundary.common import ApplicationError, checksum, new_id

PROMPTS_LOCK = 43600906
SELECTION_PROMPT = "(body->'filters'->>'prompt_id')::bigint"


def lock_extraction_prompts(conn, *, shared):
    if shared:
        conn.execute("SELECT pg_advisory_xact_lock_shared(%s)", (PROMPTS_LOCK,))
    else:
        conn.execute("SELECT pg_advisory_xact_lock(%s)", (PROMPTS_LOCK,))


def unavailable():
    return ApplicationError("DEMAND_PROMPT_UNAVAILABLE", "Промпт извлечения недоступен. Выберите действующий промпт.", 409)


def check_revision(prompt, revision):
    if revision is not None and prompt["revision"] != revision:
        raise ApplicationError("DEMAND_PROMPT_CONFLICT", "Промпт уже изменился. Откройте актуальную редакцию.", 409)


def stored_prompt(row):
    return {**row, "created_at": row["created_at"].isoformat(), "revision": str(row["revision"])}


class PostgresExtractionPrompts:
    def __init__(self, db, legacy):
        self.db = db
        self.legacy = legacy

    def active_summaries(self, legacy_prompts):
        with self.db.connection() as conn:
            stored = conn.execute("SELECT id, name, model, deleted FROM demand_extraction_prompts").fetchall()
        prompts = {row["id"]: row for row in legacy_prompts}
        for row in stored:
            if row.pop("deleted"):
                prompts.pop(row["id"], None)
            else:
                prompts[row["id"]] = row
        return [prompts[prompt_id] for prompt_id in sorted(prompts)]

    def prompt(self, prompt_id, *, with_usage=False):
        with self.db.connection() as conn:
            prompt = self._find(conn, prompt_id)
            if prompt is None:
                raise ApplicationError("DEMAND_PROMPT_NOT_FOUND", "Промпт извлечения не найден.", 404)
            if not with_usage:
                return {key: value for key, value in prompt.items() if key not in {"revision", "deleted"}}
            affected = [] if prompt["deleted"] else conn.execute(f"""
                SELECT selection_id::text, name, coalesce((body->>'auto_extract')::boolean, false) AS auto_extract
                FROM demand_selections WHERE {SELECTION_PROMPT} = %s
                ORDER BY lower(name), selection_id
                """, (prompt_id,)).fetchall()
        return {**prompt, "affected_selections": affected}

    def active(self, prompt_id, revision=None):
        with self.db.connection() as conn:
            prompt = self._active(conn, prompt_id, revision)
        return {key: value for key, value in prompt.items() if key != "deleted"}

    def _active(self, conn, prompt_id, revision):
        prompt = self._find(conn, prompt_id)
        if prompt is None or prompt["deleted"]:
            raise unavailable()
        check_revision(prompt, revision)
        return prompt

    def _find(self, conn, prompt_id):
        row = conn.execute("SELECT * FROM demand_extraction_prompts WHERE id = %s", (prompt_id,)).fetchone()
        if row is not None:
            return stored_prompt(row)
        legacy = self.legacy.prompt(prompt_id)
        return {**legacy, "revision": checksum(legacy), "deleted": False} if legacy is not None else None

    def create(self, name, prompt_text):
        try:
            with self.db.connection(write=True) as conn:
                lock_extraction_prompts(conn, shared=False)
                while True:
                    prompt_id = conn.execute("SELECT nextval('demand_extraction_prompt_id') AS id").fetchone()["id"]
                    if self.legacy.prompt_id_exists(prompt_id):
                        continue
                    row = conn.execute("""
                        INSERT INTO demand_extraction_prompts (id, name, prompt_text, revision)
                        VALUES (%s, %s, %s, %s) ON CONFLICT DO NOTHING RETURNING *
                        """, (prompt_id, name, prompt_text, new_id())).fetchone()
                    if row is not None:
                        return stored_prompt(row)
        except SequenceGeneratorLimitExceeded:
            raise ApplicationError("DEMAND_PROMPT_IDS_EXHAUSTED", "Нет свободных идентификаторов промптов извлечения.", 409) from None

    def update(self, prompt_id, revision, name, prompt_text):
        with self.db.connection(write=True) as conn:
            lock_extraction_prompts(conn, shared=False)
            prompt = self._active(conn, prompt_id, revision)
            return self._write(conn, prompt, name, prompt_text, deleted=False)

    def delete(self, prompt_id, revision):
        with self.db.connection(write=True) as conn:
            lock_extraction_prompts(conn, shared=False)
            prompt = self._active(conn, prompt_id, revision)
            self._write(conn, prompt, prompt["name"], prompt["prompt_text"], deleted=True)
            conn.execute(f"""
                UPDATE demand_selections SET body = jsonb_set(body, '{{auto_extract}}', 'false'),
                    revision = revision + 1, updated_at = clock_timestamp()
                WHERE {SELECTION_PROMPT} = %s AND (body->>'auto_extract')::boolean
                """, (prompt_id,))

    @staticmethod
    def _write(conn, prompt, name, prompt_text, *, deleted):
        row = conn.execute("""
            INSERT INTO demand_extraction_prompts (id, name, model, prompt_text, created_at, revision, deleted)
            VALUES (%s, %s, %s, %s, %s, %s, %s)
            ON CONFLICT (id) DO UPDATE SET name = excluded.name, prompt_text = excluded.prompt_text,
                revision = excluded.revision, deleted = excluded.deleted RETURNING *
            """, (prompt["id"], name, prompt["model"], prompt_text, prompt["created_at"], new_id(), deleted)).fetchone()
        return stored_prompt(row)

    def check_selection(self, conn, selection_id, prompt_id, auto_extract):
        if prompt_id is None:
            return
        lock_extraction_prompts(conn, shared=True)
        if auto_extract:
            self._active(conn, prompt_id, None)
            return
        row = conn.execute("SELECT deleted FROM demand_extraction_prompts WHERE id = %s", (prompt_id,)).fetchone()
        if row and row["deleted"] and conn.execute(f"""
            SELECT 1 FROM demand_selections WHERE selection_id = %s AND {SELECTION_PROMPT} = %s
            """, (selection_id, prompt_id)).fetchone() is None:
            raise unavailable()

    def describe_extractions(self, rows):
        extractions = [item for row in rows if (item := row.get("extraction")) and item.get("prompt_id") is not None]
        if not extractions:
            return
        with self.db.connection() as conn:
            prompts = {row["id"]: row for row in conn.execute("""
                SELECT id, name, model FROM demand_extraction_prompts WHERE id = ANY(%s::bigint[])
                """, (list({item["prompt_id"] for item in extractions}),)).fetchall()}
        for extraction in extractions:
            prompt = prompts.get(extraction["prompt_id"])
            if prompt is not None:
                extraction.update(prompt_name=prompt["name"], model=prompt["model"])
