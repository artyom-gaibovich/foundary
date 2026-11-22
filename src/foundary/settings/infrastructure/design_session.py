"""Хранение сессий и проекция разговора из сохранённых этапов."""

from foundary.common import ApplicationError
from foundary.runs.domain.execution import ERROR_MESSAGES
from foundary.settings.infrastructure.workspaces import load_workspace


def load_session(conn, session_id, *, lock=False):
    query = "SELECT * FROM profession_design_sessions WHERE session_id=%s"
    row = conn.execute(query + (" FOR UPDATE" if lock else ""), (session_id,)).fetchone()
    if row is None:
        raise ApplicationError("DESIGN_SESSION_NOT_FOUND", "Сессия разработки не найдена.", 404)
    return row


def load_messages(conn, session_id):
    return conn.execute("""
        SELECT m.message_id,m.text,m.created_at,m.operation_id,o.status,o.revision,
               s.stage_id,s.error_code,s.input->>'expected_revision_id' AS base_revision_id,
               r.body->'payload'->>'message' AS answer,r.checksum AS result_checksum,r.created_at AS answered_at,
               CASE WHEN p.result_id IS NOT NULL THEN jsonb_build_object(
                   'expected_revision_id',p.expected_revision_id,'changes',p.changes
               ) END AS proposal,
               snapshot.checksum AS snapshot_hash,snapshot.body#>>'{executor,connection_id}' AS connection_id,
               snapshot.body#>>'{source_document,version_id}' AS source_version_id,
               snapshot.body#>>'{executor,model}' AS model,d.body->>'action' AS decision
        FROM profession_design_messages m
        LEFT JOIN run_operations o ON o.operation_id=m.operation_id
        LEFT JOIN run_snapshots snapshot ON snapshot.snapshot_id=o.snapshot_id
        LEFT JOIN run_stages s ON s.operation_id=o.operation_id
        LEFT JOIN run_results r ON r.result_id=s.result_id
        LEFT JOIN profession_design_proposals p ON p.result_id=r.result_id
        LEFT JOIN run_decisions d ON d.decision_id=s.decision_id
        WHERE m.session_id=%s ORDER BY m.position
    """, (session_id,)).fetchall()


def load_draft(conn, definition_id):
    try:
        return load_workspace(conn, definition_id)
    except ApplicationError as error:
        if error.code != "SETTINGS_NOT_FOUND":
            raise
        return None


def load_active(conn):
    return conn.execute("""
        SELECT r.* FROM settings_workspaces w JOIN settings_revisions r ON r.revision_id=w.active_revision_id
        ORDER BY w.kind,w.setting_key
    """).fetchall()


def target_session(conn, operation_id):
    row = conn.execute("""
        SELECT session_id FROM profession_design_messages WHERE operation_id=%s
    """, (operation_id,)).fetchone()
    if row is None:
        raise ApplicationError("DESIGN_OPERATION_NOT_FOUND", "Операция интервью не найдена.", 404)
    return load_session(conn, row["session_id"])


class PostgresDesignReader:
    def __init__(self, db):
        self.db = db

    def list_sessions(self):
        with self.db.connection() as conn:
            return conn.execute("""
                SELECT * FROM profession_design_sessions ORDER BY created_at DESC,session_id
            """).fetchall()

    def session(self, session_id):
        with self.db.connection() as conn:
            conn.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY")
            session = load_session(conn, session_id)
            workspace = load_draft(conn, session["definition_id"])
            messages = load_messages(conn, session_id)
        for message in messages:
            if message["error_code"]:
                message["error_message"] = ERROR_MESSAGES[message["error_code"]]
        return {**session, "workspace": workspace, "messages": messages}


class PostgresDesignSessionWriter:
    def __init__(self, db):
        self.db = db

    def create(self, session, *, existing):
        with self.db.connection(write=True) as conn:
            if existing:
                workspace = load_workspace(conn, session.definition_id)
                if workspace["kind"] != "profession":
                    raise ApplicationError("DESIGN_TARGET_INVALID", "Выберите профессиональное направление.")
            conn.execute("""
                INSERT INTO profession_design_sessions(session_id,definition_id,title) VALUES (%s,%s,%s)
            """, (session.session_id, session.definition_id, session.title))


class PostgresDesignMessageWriter:
    def __init__(self, db):
        self.db = db

    def append(self, message):
        with self.db.connection(write=True) as conn:
            load_session(conn, message.session_id, lock=True)
            conn.execute("""
                INSERT INTO profession_design_messages(message_id,session_id,text) VALUES (%s,%s,%s)
                ON CONFLICT (message_id) DO NOTHING
            """, (message.message_id, message.session_id, message.text))
            stored = conn.execute("""
                SELECT session_id,text FROM profession_design_messages WHERE message_id=%s
            """, (message.message_id,)).fetchone()
            if str(stored["session_id"]) != message.session_id or stored["text"] != message.text:
                raise ApplicationError("REQUEST_MISMATCH", "Реплика уже сохранена с другим содержимым.", 409)
