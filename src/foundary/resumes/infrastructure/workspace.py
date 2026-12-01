"""Проекции резюме и атомарные команды жизненного цикла."""

from psycopg import sql
from psycopg.errors import ForeignKeyViolation

from foundary.common import ApplicationError

PAGE_SIZE = 20

VERSION_SUMMARY = """
    d.version_id, d.root_id, d.title, d.kind, d.target_key, d.target_label, d.accepted_at,
    d.archived, d.archived_at IS NOT NULL AS individually_archived,
    d.input_version_id, d.missing_links, input.accepted_at AS input_accepted_at,
    input.title AS input_title, input.target_label AS input_target_label
"""


def not_found():
    return ApplicationError("RESUME_WORKSPACE_NOT_FOUND", "Запись резюме уже недоступна.", 404)


def blocked(reasons):
    return ApplicationError("RESUME_DELETE_BLOCKED", "Удаление недоступно. Запись можно архивировать.",
                            409, details=tuple({"reason": reason} for reason in reasons))


def active_source(conn, version_id, *, lock=False):
    if lock:
        # Порядок блокировок совпадает с командами жизненного цикла.
        root = conn.execute("""
            SELECT r.resume_id FROM resume_workspace_roots r JOIN resume_workspace_versions w
                ON w.root_id=r.resume_id WHERE w.version_id=%s FOR SHARE OF r
            """, (version_id,)).fetchone()
        if root:
            conn.execute("SELECT 1 FROM resume_workspace_versions WHERE version_id=%s FOR SHARE", (version_id,))
    row = conn.execute("""
        SELECT w.root_id::text, w.archived_at IS NOT NULL OR r.archived_at IS NOT NULL AS archived
        FROM resume_workspace_versions w JOIN resume_workspace_roots r ON r.resume_id=w.root_id
        WHERE w.version_id=%s
        """, (version_id,)).fetchone()
    if row is None or row["archived"]:
        raise ApplicationError("RESUME_INPUT_INACTIVE",
                               "Восстановите резюме или выберите доступную активную версию.", 409)
    return row["root_id"]


def paginated(conn, query, args, page, size=PAGE_SIZE, *, order):
    total = conn.execute(query + " SELECT count(*) AS total FROM matching", args).fetchone()["total"]
    page = min(page, max(1, (total + size - 1) // size))
    items = conn.execute(query + f" SELECT * FROM matching ORDER BY {order} LIMIT %(limit)s OFFSET %(offset)s",
                         {**args, "limit": size, "offset": (page - 1) * size}).fetchall()
    return {"items": items, "total": total, "page": page, "size": size}


class PostgresResumeWorkspaceReader:
    def __init__(self, db):
        self.db = db

    def candidates(self):
        with self.db.connection() as conn:
            return conn.execute("""
                SELECT DISTINCT ON (v.candidate_id) v.candidate_id AS id,
                       coalesce(nullif(person.values->>'full_name',''), nullif(person.values->>'name',''), 'Кандидат без имени') AS label
                FROM resume_versions v
                LEFT JOIN LATERAL (
                    SELECT e->'values' AS values FROM jsonb_array_elements(v.body->'entities') e
                    WHERE e->>'type' IN ('person','resume') LIMIT 1
                ) person ON true
                ORDER BY v.candidate_id, v.accepted_at DESC, v.version_id DESC
                """).fetchall()

    def list(self, query):
        args = {"archived": query.archived, "kind": query.kind, "direction": query.direction,
                "search": query.search.strip()}
        with self.db.connection() as conn:
            conn.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY")
            page = paginated(conn, """
                WITH identities AS (
                    SELECT DISTINCT ON (root_id) root_id,title,direction_id,direction
                    FROM resume_workspace_documents
                    ORDER BY root_id, (kind='source') DESC, archived, accepted_at DESC, version_id DESC
                ), displayed AS (
                    SELECT DISTINCT ON (root_id) root_id, version_id, missing_links
                    FROM resume_workspace_documents WHERE archived=%(archived)s
                    ORDER BY root_id, (kind='source') DESC, accepted_at DESC, version_id DESC
                ), statistics AS (
                    SELECT root_id, count(*) FILTER (WHERE archived=%(archived)s) AS version_count,
                        count(DISTINCT (kind,target_key)) FILTER (
                            WHERE archived=%(archived)s AND kind IN ('niche','point')) AS target_count,
                        count(*) FILTER (WHERE archived) AS archived_count,
                        max(updated_at) AS updated_at
                    FROM resume_workspace_documents GROUP BY root_id
                ), matching AS (
                    SELECT d.*, i.title, i.direction_id, i.direction,
                        s.version_count, s.target_count, s.archived_count, s.updated_at,
                        r.archived_at IS NOT NULL AS root_archived
                    FROM displayed d JOIN statistics s USING(root_id)
                    JOIN identities i USING(root_id)
                    JOIN resume_workspace_roots r ON r.resume_id=d.root_id
                    WHERE (%(direction)s::text IS NULL OR i.direction_id=%(direction)s)
                    AND EXISTS (
                        SELECT 1 FROM resume_workspace_documents v WHERE v.root_id=d.root_id
                        AND v.archived=%(archived)s AND (%(kind)s::text IS NULL OR v.kind=%(kind)s)
                        AND (%(search)s='' OR strpos(lower(i.title),lower(%(search)s))>0
                             OR strpos(lower(v.target_label),lower(%(search)s))>0)
                    )
                )
                """, args, query.page, query.size,
                order="updated_at ASC, root_id" if query.oldest_first else "updated_at DESC, root_id")
            page["directions"] = conn.execute("""
                SELECT DISTINCT ON (direction_id) direction_id, direction
                FROM resume_workspace_documents
                ORDER BY direction_id, accepted_at DESC, version_id DESC
                """).fetchall()
            return page

    def version_options(self):
        with self.db.connection() as conn:
            return conn.execute("""
                WITH identities AS (
                    SELECT DISTINCT ON (root_id) root_id, title
                    FROM resume_workspace_documents
                    ORDER BY root_id, (kind='source') DESC, archived, accepted_at DESC, version_id DESC
                )
                SELECT v.version_id, v.accepted_at, i.title, d.direction, d.kind,
                       d.target_label, d.archived, d.missing_links
                FROM resume_versions v
                LEFT JOIN resume_workspace_documents d USING (version_id)
                LEFT JOIN identities i ON i.root_id=d.root_id
                ORDER BY v.accepted_at DESC, v.version_id
                """).fetchall()

    def groups(self, resume_id, archived, page):
        with self.db.connection() as conn:
            conn.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY")
            root = conn.execute("SELECT * FROM resume_workspace_roots WHERE resume_id=%s", (resume_id,)).fetchone()
            if root is None:
                raise not_found()
            data = paginated(conn, """
                WITH ranked AS (
                    SELECT kind, target_key, target_label, accepted_at, version_id, archived, missing_links,
                        count(*) OVER target AS version_count,
                        count(*) FILTER (WHERE archived) OVER target AS archived_count,
                        first_value(version_id) OVER (
                            PARTITION BY kind,target_key ORDER BY archived,accepted_at DESC,version_id DESC
                        ) AS preferred_id,
                        bool_or(NOT archived) OVER target AS has_active
                    FROM resume_workspace_documents WHERE root_id=%(resume)s
                    WINDOW target AS (PARTITION BY kind,target_key)
                ), matching AS (
                    SELECT DISTINCT ON (kind,target_key) kind,target_key,target_label,version_count,archived_count,
                        CASE WHEN has_active THEN preferred_id END AS active_version_id,
                        accepted_at, version_id
                    FROM ranked
                    WHERE NOT %(archived)s OR archived_count>0
                    ORDER BY kind,target_key,archived,accepted_at DESC,version_id DESC
                )
                """, {"resume": resume_id, "archived": archived}, page,
                order="(kind='source') DESC, accepted_at DESC, kind, target_key")
            return {**data, "root_archived": root["archived_at"] is not None}

    def history(self, resume_id, kind, key, page):
        with self.db.connection() as conn:
            conn.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY")
            return paginated(conn, f"""
                WITH matching AS (
                    SELECT {VERSION_SUMMARY}
                    FROM resume_workspace_documents d
                    LEFT JOIN resume_workspace_documents input ON input.version_id=d.input_version_id
                    WHERE d.root_id=%(resume)s AND d.kind=%(kind)s AND d.target_key=%(key)s
                )
                """, {"resume": resume_id, "kind": kind, "key": key}, page,
                order="accepted_at DESC, version_id DESC")

    def version(self, version_id):
        with self.db.connection() as conn:
            row = conn.execute(f"""
                SELECT {VERSION_SUMMARY}, r.archived_at IS NOT NULL AS root_archived
                FROM resume_workspace_documents d
                JOIN resume_workspace_roots r ON r.resume_id=d.root_id
                LEFT JOIN resume_workspace_documents input ON input.version_id=d.input_version_id
                WHERE d.version_id=%s
                """, (version_id,)).fetchone()
        if row is None:
            raise not_found()
        return row


# Входные проверки принадлежат черновику. Остальные снимки и вложения
# могут ссылаться на принятую версию даже без отдельной колонки.
EMBEDDED_HISTORY = (
    ("run_snapshots", "body", "operation_id", "Операции и снимки"),
    ("run_stages", "input", "operation_id", "Входы этапов"),
    ("run_results", "body", "attempt", "Результаты операций"),
    ("run_artifacts", "body", "snapshot", "Артефакты операций"),
    ("run_decisions", "body", "operation_id", "Решения по операциям"),
    ("run_acceptance_events", "payload", "operation_id", "Принятие результатов"),
    ("file_artifacts", "provenance", None, "Файлы и экспорты"),
    ("resume_versions", "body", None, "Другие версии резюме"),
)

DIRECT_HISTORY = (
    ("legacy_documents", "Перенесённая история"),
    ("resume_acceptance_receipts", "Принятые результаты адаптации"),
    ("employer_follow_ups", "Письма и анализы отказов"),
    ("file_artifacts", "Файлы и экспорты"),
    ("hh_publications", "Публикации"),
    ("vacancy_match_subscriptions", "Подписки на совпадения"),
    ("vacancy_match_recommendations", "История совпадений"),
)


def dependencies(conn, ids):
    result = []
    for table, reason in DIRECT_HISTORY:
        if conn.execute(sql.SQL("SELECT 1 FROM {} WHERE version_id=ANY(%s) LIMIT 1")
                        .format(sql.Identifier(table)), (ids,)).fetchone():
            result.append(reason)
    if conn.execute("""
        SELECT 1 FROM resume_versions WHERE parent_version_id=ANY(%s) AND NOT version_id=ANY(%s)
        UNION ALL
        SELECT 1 FROM resume_workspace_versions WHERE input_version_id=ANY(%s) AND NOT version_id=ANY(%s)
        UNION ALL
        SELECT 1 FROM resume_review_drafts WHERE parent_version_id=ANY(%s)
        LIMIT 1
        """, (ids, ids, ids, ids, ids)).fetchone():
        result.append("Редакции и другие версии, использующие этот документ")
    for table, column, operation, reason in EMBEDDED_HISTORY:
        filter_sql, params = sql.SQL(""), [ids]
        if table == "resume_versions":
            filter_sql = sql.SQL(" AND NOT entry.version_id=ANY(%s)")
            params.append(ids)
        operation_id = {
            "snapshot": sql.SQL("(SELECT operation_id FROM run_snapshots WHERE snapshot_id=entry.snapshot_id)"),
            "attempt": sql.SQL("(SELECT s.operation_id FROM run_attempts a JOIN run_stages s USING(stage_id) WHERE a.attempt_id=entry.result_id)"),
            "operation_id": sql.SQL("entry.operation_id"),
        }.get(operation)
        if operation_id is not None:
            filter_sql = sql.SQL("""
                AND NOT EXISTS (SELECT 1 FROM resume_import_operations i
                    WHERE i.operation_id={} AND i.draft_id=ref.id)
            """).format(operation_id)
        if conn.execute(sql.SQL("""
            SELECT 1 FROM {} entry CROSS JOIN unnest(%s::uuid[]) AS ref(id)
            WHERE resume_document_mentions(entry.{},ref.id) {} LIMIT 1
            """).format(sql.Identifier(table), sql.Identifier(column), filter_sql), params).fetchone():
            result.append(reason)
    return list(dict.fromkeys(result))


class PostgresResumeWorkspaceWriter:
    def __init__(self, db):
        self.db = db

    @staticmethod
    def lock_root(conn, object_id, version):
        if version:
            row = conn.execute("SELECT root_id FROM resume_workspace_versions WHERE version_id=%s", (object_id,)).fetchone()
            if row is None:
                raise not_found()
            object_id = row["root_id"]
        root = conn.execute("SELECT * FROM resume_workspace_roots WHERE resume_id=%s FOR UPDATE", (object_id,)).fetchone()
        if root is None:
            raise not_found()
        return root

    def set_archived(self, object_id, *, version, archived):
        with self.db.connection(write=True) as conn:
            root = self.lock_root(conn, object_id, version)
            if version and not archived and root["archived_at"] is not None:
                raise ApplicationError("RESUME_ROOT_ARCHIVED", "Сначала восстановите исходное резюме.", 409)
            table, column = ("resume_workspace_versions", "version_id") if version else (
                "resume_workspace_roots", "resume_id")
            row = conn.execute(sql.SQL("""
                UPDATE {} SET archived_at=CASE WHEN %s THEN clock_timestamp() END, changed_at=clock_timestamp()
                WHERE {}=%s AND (archived_at IS NOT NULL)<>%s RETURNING {}
                """).format(*(sql.Identifier(name) for name in (table, column, column))),
                (archived, object_id, archived)).fetchone()
            if not row and version and not conn.execute(
                "SELECT 1 FROM resume_workspace_versions WHERE version_id=%s", (object_id,),
            ).fetchone():
                raise not_found()

    def delete(self, object_id, *, version):
        try:
            with self.db.connection(write=True) as conn:
                root = self.lock_root(conn, object_id, version)
                rows = conn.execute("""
                    SELECT version_id,kind,missing_links FROM resume_workspace_versions
                    WHERE root_id=%s ORDER BY version_id
                    """, (root["resume_id"],)).fetchall()
                chosen = [row for row in rows if not version or str(row["version_id"]) == object_id]
                if not chosen:
                    raise not_found()
                if any(row["missing_links"] or row["kind"] != "source" for row in chosen) and not version:
                    raise blocked(["Есть адаптации или версии с неполными сведениями о связях."])
                if any(row["missing_links"] for row in chosen):
                    raise blocked(["Связи версии подтверждены не полностью."])
                if version and chosen[0]["kind"] == "source" and sum(r["kind"] == "source" for r in rows) == 1:
                    raise blocked(["Последняя исходная версия удаляется вместе с резюме."])
                ids = [row["version_id"] for row in chosen]
                conn.execute("SELECT draft_id FROM resume_review_drafts WHERE draft_id=ANY(%s) ORDER BY draft_id FOR UPDATE",
                             (ids,)).fetchall()
                conn.execute("SELECT version_id FROM resume_versions WHERE version_id=ANY(%s) ORDER BY version_id FOR UPDATE",
                             (ids,)).fetchall()
                reasons = dependencies(conn, ids)
                if reasons:
                    raise blocked(reasons)
                conn.execute("INSERT INTO deleted_resume_versions SELECT unnest(%s::uuid[])", (ids,))
                conn.execute("SELECT set_config('foundary.resume_workspace_delete','on',true)")
                conn.execute("DELETE FROM accepted_resume_inputs WHERE version_id=ANY(%s)", (ids,))
                self.delete_owned_drafts(conn, ids)
                conn.execute("DELETE FROM resume_workspace_versions WHERE version_id=ANY(%s)", (ids,))
                conn.execute("DELETE FROM resume_versions WHERE version_id=ANY(%s)", (ids,))
                if not version:
                    conn.execute("DELETE FROM resume_workspace_roots WHERE resume_id=%s", (root["resume_id"],))
        except ForeignKeyViolation:
            raise blocked(["У записи есть сохранённые связанные материалы."]) from None


    @staticmethod
    def delete_owned_drafts(conn, ids):
        # Черновики, к которым обращаются другие процессы, сохраняются вместе с их историей.
        owned = conn.execute("""
            SELECT d.draft_id FROM resume_review_drafts d
            WHERE d.draft_id=ANY(%s)
              AND NOT EXISTS (SELECT 1 FROM resume_import_operations i WHERE i.draft_id=d.draft_id)
              AND NOT EXISTS (SELECT 1 FROM resume_input_reports r WHERE r.draft_id=d.draft_id AND r.operation_id IS NOT NULL)
              AND NOT EXISTS (SELECT 1 FROM resume_review_drafts v WHERE v.previous_draft_id=d.draft_id)
            ORDER BY d.draft_id FOR UPDATE
            """, (ids,)).fetchall()
        draft_ids = [row["draft_id"] for row in owned]
        conn.execute("DELETE FROM resume_input_reports WHERE draft_id=ANY(%s)", (draft_ids,))
        conn.execute("DELETE FROM resume_review_drafts WHERE draft_id=ANY(%s)", (draft_ids,))
