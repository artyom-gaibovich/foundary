"""Отдельное чтение подключений и транзакционные команды PostgreSQL."""

from foundary.common import ApplicationError
from foundary.runs.domain.connection import Connection, RUNNER_TTL_SECONDS, SealedCredential


def connection_conflict():
    return ApplicationError("CONNECTION_CONFLICT", "Подключение изменилось. Обновите страницу и повторите.", 409)


def project(row):
    return {
        "connection_id": str(row["connection_id"]), "revision_id": str(row["revision_id"]), "name": row["name"],
        "adapter_type": row["adapter_type"], "model": row["model"], "endpoint": row["endpoint"],
        "credential": {"configured": row["mask"] is not None, "mask": row["mask"], "updated_at": row["credential_updated_at"]},
        "check_code": row["check_code"], "checked_at": row["checked_at"], "recent_check": row["recent_check"],
    }


class PostgresConnectionReader:
    def __init__(self, db):
        self.db = db

    def list(self):
        return self._read()

    def get(self, connection_id):
        rows = self._read(connection_id)
        if not rows:
            raise ApplicationError("CONNECTION_NOT_FOUND", "Подключение не найдено.", 404)
        return rows[0]

    def _read(self, connection_id=None):
        where = "WHERE c.connection_id=%s" if connection_id else ""
        with self.db.connection() as conn:
            rows = conn.execute(f"""
                SELECT c.*, k.mask, k.updated_at AS credential_updated_at,
                       COALESCE(c.checked_at > clock_timestamp() - interval '5 minutes', false) AS recent_check
                FROM model_connections c LEFT JOIN model_credentials k USING (connection_id)
                {where} ORDER BY lower(c.name), c.connection_id
                """, (connection_id,) if connection_id else ()).fetchall()
        return [project(row) for row in rows]

    def credential(self, connection_id, endpoint):
        with self.db.connection() as conn:
            row = conn.execute("""
                SELECT k.credential_revision, k.nonce, k.ciphertext, k.mask,
                       c.endpoint = %s AS current_endpoint,
                       k.endpoint = %s AS credential_endpoint
                FROM model_connections c LEFT JOIN model_credentials k USING (connection_id)
                WHERE c.connection_id=%s AND c.adapter_type='openai_compatible_chat'
                """, (endpoint, endpoint, connection_id)).fetchone()
        if row is None or not row["current_endpoint"] or (row["mask"] is not None and not row["credential_endpoint"]):
            raise ApplicationError("CREDENTIAL_ENDPOINT_CHANGED",
                                   "Ключ для адреса из снимка недоступен. Выберите подключение в новом запуске.", 409)
        if row["mask"] is None:
            return None
        return SealedCredential(str(row["credential_revision"]), bytes(row["nonce"]),
                                bytes(row["ciphertext"]), row["mask"])


class PostgresConnectionWriter:
    def __init__(self, db):
        self.db = db

    def save(self, value: Connection, expected_revision, credential_action, sealed):
        with self.db.connection(write=True) as conn:
            if expected_revision is None:
                row = conn.execute("""
                    INSERT INTO model_connections(connection_id,revision_id,name,adapter_type,model,endpoint)
                    VALUES (%s,%s,%s,%s,%s,%s) ON CONFLICT (connection_id) DO NOTHING RETURNING connection_id
                    """, (value.connection_id, value.revision_id, value.name, value.adapter_type,
                          value.model, value.endpoint)).fetchone()
            else:
                old = conn.execute("""
                    SELECT c.adapter_type,c.endpoint,k.mask FROM model_connections c
                    LEFT JOIN model_credentials k USING (connection_id)
                    WHERE c.connection_id=%s AND c.revision_id=%s FOR UPDATE OF c
                    """, (value.connection_id, expected_revision)).fetchone()
                if old is None:
                    raise connection_conflict()
                if old["adapter_type"] != value.adapter_type:
                    raise ApplicationError("CONNECTION_TYPE_IMMUTABLE", "Создайте отдельное подключение для другого типа.")
                if old["mask"] and old["endpoint"] != value.endpoint and credential_action == "keep":
                    raise ApplicationError("CREDENTIAL_ADDRESS_CHANGED", "При смене адреса задайте новый ключ или явно очистите сохранённый.")
                row = conn.execute("""
                    UPDATE model_connections SET revision_id=%s,name=%s,model=%s,endpoint=%s,
                        checked_at=NULL,check_code=NULL,updated_at=clock_timestamp()
                    WHERE connection_id=%s RETURNING connection_id
                    """, (value.revision_id, value.name, value.model, value.endpoint, value.connection_id)).fetchone()
            if not row:
                raise connection_conflict()
            if credential_action == "clear":
                conn.execute("DELETE FROM model_credentials WHERE connection_id=%s", (value.connection_id,))
            elif sealed:
                conn.execute("""
                    INSERT INTO model_credentials(connection_id,credential_revision,endpoint,nonce,ciphertext,mask)
                    VALUES (%s,%s,%s,%s,%s,%s)
                    ON CONFLICT (connection_id) DO UPDATE SET credential_revision=EXCLUDED.credential_revision,
                        endpoint=EXCLUDED.endpoint,nonce=EXCLUDED.nonce,ciphertext=EXCLUDED.ciphertext,
                        mask=EXCLUDED.mask,updated_at=clock_timestamp()
                    """, (value.connection_id, sealed.revision, value.endpoint, sealed.nonce,
                          sealed.ciphertext, sealed.mask))

    def delete(self, connection_id, expected_revision):
        with self.db.connection(write=True) as conn:
            row = conn.execute("""
                DELETE FROM model_connections WHERE connection_id=%s AND revision_id=%s RETURNING connection_id
                """, (connection_id, expected_revision)).fetchone()
        if row is None:
            raise connection_conflict()

    def record_check(self, connection_id, revision_id, code):
        with self.db.connection(write=True) as conn:
            conn.execute("""
                UPDATE model_connections SET check_code=%s,checked_at=clock_timestamp()
                WHERE connection_id=%s AND revision_id=%s
                """, (code, connection_id, revision_id))


class PostgresRunnerReader:
    def __init__(self, db):
        self.db = db

    def active(self):
        with self.db.connection() as conn:
            return conn.execute("""
                SELECT worker_id,state,models,seen_at FROM codex_runner_presence
                WHERE seen_at > clock_timestamp() - make_interval(secs => %s)
                ORDER BY seen_at DESC
                """, (RUNNER_TTL_SECONDS,)).fetchall()


class PostgresRunnerWriter:
    def __init__(self, db):
        self.db = db

    def pulse(self, worker_id, state, models):
        with self.db.connection(write=True) as conn:
            conn.execute("""
                DELETE FROM codex_runner_presence WHERE seen_at < clock_timestamp() - interval '1 day'
                """)
            conn.execute("""
                INSERT INTO codex_runner_presence(worker_id,state,models) VALUES (%s,%s,%s)
                ON CONFLICT (worker_id) DO UPDATE SET state=EXCLUDED.state,models=EXCLUDED.models,
                    seen_at=clock_timestamp()
                """, (worker_id, state, list(models)))

    def unregister(self, worker_id):
        with self.db.connection(write=True) as conn:
            conn.execute("DELETE FROM codex_runner_presence WHERE worker_id=%s", (worker_id,))
