"""Транзакционные указатели, история и каталог редактора в PostgreSQL."""

import json

from psycopg.errors import UniqueViolation
from psycopg.types.json import Jsonb

from foundary.common import ApplicationError, checksum
from foundary.settings.domain.workspace import assign_rule_revisions, validate_inheritance

# Один порядок записи защищает ещё не существующие workspaces и изменения цепочки родителей.
SETTINGS_LOCK = 43600903

WORKSPACE = """
SELECT w.definition_id, w.kind, w.setting_key AS key,
       a.revision_id AS active_revision_id, a.body AS active_body,
       r.revision_id AS latest_revision_id, r.body AS latest_body,
       e.stage AS latest_stage
FROM settings_workspaces w
JOIN settings_revisions r ON r.revision_id=w.latest_revision_id
JOIN settings_workspace_entries e ON e.revision_id=r.revision_id
LEFT JOIN settings_revisions a ON a.revision_id=w.active_revision_id
"""


def catalog_item(row):
    body = row["latest_body"]
    label = body["structure"]["label"] if row["kind"] == "profession" else body["label"]
    active = row["active_body"]
    active_label = (active["structure"]["label"] if row["kind"] == "profession" else active["label"]) if active else None
    return {**{key: row[key] for key in ("definition_id", "kind", "key", "active_revision_id", "latest_revision_id", "latest_stage")},
            "label": label, "active_label": active_label}


def load_workspace(conn, definition_id):
    row = conn.execute(WORKSPACE + " WHERE w.definition_id=%s", (definition_id,)).fetchone()
    if row is None:
        raise ApplicationError("SETTINGS_NOT_FOUND", "Рабочая область не найдена.", 404)
    return {
        **catalog_item(row),
        "latest": {"revision_id": row["latest_revision_id"], "body": row["latest_body"], "stage": row["latest_stage"]},
        "active": {"revision_id": row["active_revision_id"], "body": row["active_body"], "stage": "active"} if row["active_revision_id"] else None,
    }


def load_entry(conn, definition_id, revision_id):
    row = conn.execute("""
        SELECT r.*,e.stage FROM settings_revisions r
        JOIN settings_workspace_entries e USING (revision_id)
        WHERE r.definition_id=%s AND r.revision_id=%s
    """, (definition_id, revision_id)).fetchone()
    if row is None:
        raise ApplicationError("SETTINGS_NOT_FOUND", "Редакция этой рабочей области не найдена.", 404)
    return row


class PostgresWorkspaceReader:
    def __init__(self, db):
        self.db = db

    def catalog(self):
        with self.db.connection() as conn:
            rows = conn.execute(WORKSPACE + " ORDER BY w.kind,w.setting_key").fetchall()
            return [catalog_item(row) for row in rows]

    def workspace(self, definition_id):
        with self.db.connection() as conn:
            return load_workspace(conn, definition_id)

    def entries(self, definition_id):
        with self.db.connection() as conn:
            return conn.execute("""
                SELECT r.*,e.stage FROM settings_revisions r
                JOIN settings_workspace_entries e USING (revision_id)
                WHERE r.definition_id=%s ORDER BY e.ordinal DESC
            """, (definition_id,)).fetchall()

    def entry(self, definition_id, revision_id):
        with self.db.connection() as conn:
            return load_entry(conn, definition_id, revision_id)

    def active_workspaces(self):
        with self.db.connection() as conn:
            return conn.execute("""
                SELECT r.* FROM settings_workspaces w
                JOIN settings_revisions r ON r.revision_id=w.active_revision_id
                WHERE w.active_revision_id IS NOT NULL ORDER BY w.kind,w.setting_key
            """).fetchall()


def active_parents(conn):
    rows = conn.execute("""
        SELECT w.definition_id,r.body->>'parent_id' AS parent_id
        FROM settings_workspaces w JOIN settings_revisions r ON r.revision_id=w.active_revision_id
        WHERE w.kind='profession'
    """).fetchall()
    return {str(row["definition_id"]): row["parent_id"] for row in rows}


def register_rules(conn, rules):
    revision_ids = [rule["revision_id"] for rule in rules]
    if not revision_ids:
        return
    rows = conn.execute("""
        SELECT revision_id,checksum FROM settings_rule_revisions WHERE revision_id=ANY(%s::uuid[])
    """, (revision_ids,)).fetchall()
    known = {str(row["revision_id"]): row["checksum"] for row in rows}
    assign_rule_revisions(rules, known)
    for rule in rules:
        if rule["revision_id"] not in known:
            conn.execute("INSERT INTO settings_rule_revisions(revision_id,checksum) VALUES (%s,%s)",
                         (rule["revision_id"], checksum(rule)))


class PostgresWorkspaceWriter:
    def __init__(self, db):
        self.db = db

    def save(self, update):
        rev = update.revision
        try:
            with self.db.connection(write=True) as conn:
                conn.execute("SELECT pg_advisory_xact_lock(%s)", (SETTINGS_LOCK,))
                current = conn.execute("SELECT * FROM settings_workspaces WHERE definition_id=%s", (rev.definition_id,)).fetchone()
                actual = str(current["latest_revision_id"]) if current else None
                if actual != update.expected_revision_id:
                    raise ApplicationError("REVISION_CONFLICT", "Другой редактор уже сохранил изменения.", 409,
                                           details=({"path": "expected_revision_id", "reason": actual or "Настройки ещё не сохранены."},))
                if current and (current["kind"] != rev.kind or current["setting_key"] != update.key):
                    raise ApplicationError("SETTINGS_IDENTITY_INVALID", "В сохранённой рабочей области код и вид неизменяемы.")
                if not current and conn.execute("SELECT 1 FROM settings_revisions WHERE definition_id=%s LIMIT 1", (rev.definition_id,)).fetchone():
                    raise ApplicationError("SETTINGS_IDENTITY_INVALID", "Этот идентификатор принадлежит ранее сохранённой структуре.", 409)
                body = json.loads(rev.body_json)
                if rev.kind == "profession":
                    validate_inheritance(active_parents(conn), rev.definition_id, body["parent_id"])
                register_rules(conn, body["rules"])
                conn.execute("""
                    INSERT INTO settings_revisions(revision_id,definition_id,kind,body,checksum,actor,reason,restored_from)
                    VALUES (%s,%s,%s,%s,%s,%s,%s,%s)
                """, (rev.revision_id, rev.definition_id, rev.kind, Jsonb(body), checksum(body), rev.audit.actor, rev.audit.reason, rev.restored_from))
                conn.execute("INSERT INTO settings_workspace_entries(revision_id,stage) VALUES (%s,%s)", (rev.revision_id, update.stage))
                active = rev.revision_id if update.stage == "active" else current["active_revision_id"] if current else None
                conn.execute("""
                    INSERT INTO settings_workspaces(definition_id,kind,setting_key,active_revision_id,latest_revision_id)
                    VALUES (%s,%s,%s,%s,%s)
                    ON CONFLICT (definition_id) DO UPDATE
                    SET latest_revision_id=excluded.latest_revision_id,active_revision_id=excluded.active_revision_id
                """, (rev.definition_id, rev.kind, update.key, active, rev.revision_id))
                return load_workspace(conn, rev.definition_id)
        except UniqueViolation:
            raise ApplicationError("SETTINGS_KEY_CONFLICT", "Рабочая область с таким кодом уже существует.", 409,
                                   details=({"path": "body.key", "reason": "Укажите уникальный код."},)) from None


class PostgresImportedSettingsReader:
    def __init__(self, db):
        self.db = db

    def imported(self, tables):
        with self.db.connection() as conn:
            structures = conn.execute("""
                SELECT revision_id,definition_id,body->>'label' AS label,body->'sections' AS sections
                FROM settings_revisions WHERE kind='legacy_structure' ORDER BY created_at
            """).fetchall()
            rows = conn.execute("""
                SELECT source_table,target_id,source_body FROM legacy_rows
                WHERE source_table=ANY(%s) ORDER BY source_table,source_key
            """, (list(tables),)).fetchall()
        return structures, rows
