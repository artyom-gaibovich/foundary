"""Локальный браузерный стенд на одноразовой базе с настоящей очередью."""

import os
from pathlib import Path
import signal
import sys
from tempfile import TemporaryDirectory
from threading import Event, Thread
from uuid import uuid4

from psycopg import connect, sql
from psycopg.conninfo import make_conninfo
import uvicorn

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tests/admin"))

from conftest import contracts
from test_operation_execution import Operations, claim_and_start, result, resume_ready
from foundary.common import canonical
from foundary.runs.domain.execution import StageDefinition
from foundary.runs.infrastructure.worker import StageWorker
from foundary.runtime.api import create_app
from foundary.runtime.bootstrap import build_services
from foundary.storage.migrations import migrate
from foundary.storage.postgres import Database


class CancellableExecutor:
    def __init__(self, called):
        self.called = called

    def execute(self, value, stop):
        self.called.set()
        stop.wait(240)
        return result(kind="cover_letter")


def terminate(signum, frame):
    # Uvicorn повторно доставляет SIGTERM после завершения ASGI lifespan.
    raise SystemExit(0)


def run(db, files_root):
    services = build_services(db, files_root)
    ops = Operations(db, files_root, contracts.__wrapped__())
    ops.prepare(stages=(StageDefinition("semantic_review", "Ожидает подтверждения структуры",
                                        '{"details":"Утверждённый вход"}', "report", True),))
    resume_ready(ops)
    ops.prepare(stages=(StageDefinition("cover_letter", "Активный этап для отмены", "{}", "report"),))
    long_value = "непрерывно" * 140
    ops.prepare(stages=(StageDefinition("semantic_review", "Проверка длинного содержания",
                                        canonical({"source": long_value}), "report"),))
    lease = claim_and_start(services.stage_queue)
    services.stage_queue.fail(lease.authority, "EXECUTOR_RESPONSE_INVALID")
    assert len(ops.read(lease.authority.operation_id)["attempts"]) == 1

    called = Event()
    worker = StageWorker(services.stage_queue, "browser-test-worker",
                         {"cover_letter": CancellableExecutor(called)}, heartbeat_seconds=0.2)
    Thread(target=worker.run_one, daemon=True).start()
    if not called.wait(5):
        raise RuntimeError("Исполнитель не начал этап браузерного сценария.")
    app = create_app(services, readiness=lambda: db.ready(ROOT / "migrations/admin"),
                     storage_status=lambda: {"backend": "postgres"}, static_dir=ROOT / "frontend/dist",
                     execution_maintenance=True)
    uvicorn.run(app, host="127.0.0.1", port=int(os.environ.get("FOUNDRY_04_PORT", "11185")), access_log=False)


if __name__ == "__main__":
    signal.signal(signal.SIGTERM, terminate)
    values = {}
    keys = {"ADMIN_PG_USER", "ADMIN_PG_PASSWORD", "ADMIN_PG_DATABASE", "ADMIN_PG_PORT"}
    for line in (ROOT / ".env").read_text().splitlines():
        key, separator, value = line.partition("=")
        if separator and key in keys:
            values[key] = value.strip().strip('"').strip("'")
    source = {"host": "127.0.0.1", "port": values["ADMIN_PG_PORT"], "dbname": values["ADMIN_PG_DATABASE"],
              "user": values["ADMIN_PG_USER"], "password": values["ADMIN_PG_PASSWORD"]}
    name = "fndr_browser_04_" + uuid4().hex[:12]
    with connect(make_conninfo(**source), autocommit=True) as conn:
        conn.execute(sql.SQL("CREATE DATABASE {}").format(sql.Identifier(name)))
    try:
        print(f"Одноразовая база стенда: {name}", flush=True)
        db = Database(make_conninfo(**{**source, "dbname": name}))
        migrate(db, ROOT / "migrations/admin")
        with db.connection() as conn:
            conn.execute("UPDATE admin_runtime SET backend='postgres' WHERE singleton")
        with TemporaryDirectory(prefix="fndr_browser_04_") as temporary_files:
            run(db, temporary_files)
    finally:
        with connect(make_conninfo(**source), autocommit=True) as conn:
            conn.execute(sql.SQL("DROP DATABASE {} WITH (FORCE)").format(sql.Identifier(name)))
