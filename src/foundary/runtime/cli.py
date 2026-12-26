"""Операторские команды хранения; перенос никогда не вызывается при запуске API."""

import argparse
import json
import os
from pathlib import Path
import sys
from threading import Event, Thread
from time import sleep
from psycopg import OperationalError
from foundary.common import ApplicationError, canonical, new_id
from foundary.runtime_logging import configure_runtime_logging, write_event
from foundary.runs.domain.execution import POLL
from foundary.storage.postgres import Database
from foundary.storage.migrations import migrate
from foundary.storage.legacy import ClickHouseSource, analyze, copy_rows, verify, cutover
from foundary.storage.backup import backup, restore
from foundary.storage.legacy_resume import materialize_documents
from foundary.demand.infrastructure.clickhouse import clickhouse_client


def parser():
    p = argparse.ArgumentParser(description="Хранение и безопасный перенос foundary")
    p.add_argument("command", choices=["migrate", "analyze", "copy", "verify", "cutover", "backup", "restore", "provider-worker", "collection-worker"])
    p.add_argument("--report", type=Path)
    p.add_argument("--expected-report-hash")
    p.add_argument("--confirm-source-quiesced", action="store_true")
    p.add_argument("--directory", type=Path)
    p.add_argument("--unavailable-manifest", type=Path)
    return p


def run_provider_worker(db, migrations):
    from foundary.runtime.bootstrap import build_manual_extraction_worker, build_provider_worker

    configure_runtime_logging("worker")
    db.ready(migrations)
    worker = build_provider_worker(db, f"provider-{new_id()}")
    done = Event()
    extraction = build_manual_extraction_worker(db)
    Thread(target=poll_background_worker, args=(extraction, done, "VACANCY_EXTRACTION_WORKER_FAILED"), name="vacancy-extraction", daemon=True).start()
    try:
        while True:
            try:
                if worker.run_one():
                    continue
            except OperationalError:
                pass
            sleep(POLL)
    except KeyboardInterrupt:
        return 0
    finally:
        done.set()


def poll_background_worker(worker, done, failure_code):
    while not done.is_set():
        try:
            if worker.run_one():
                continue
        except ApplicationError as error:
            if error.code != "STORAGE_NOT_ACTIVATED":
                write_event("operation.maintenance.failed", level="ERROR", outcome="failed", error_code=error.code)
        except Exception:
            write_event("operation.maintenance.failed", level="ERROR", outcome="failed",
                        error_code=failure_code)
        done.wait(POLL)


def run_collection_worker(db, migrations):
    from foundary.runtime.bootstrap import build_collection_worker, build_match_worker, build_resume_worker

    configure_runtime_logging("worker")
    db.ready(migrations)
    worker = build_collection_worker(db)
    matches = build_match_worker(db)
    done = Event()
    Thread(target=poll_background_worker, name="resume-collection", daemon=True,
           args=(build_resume_worker(db), done, "RESUME_COLLECTION_WORKER_FAILED")).start()
    try:
        while True:
            try:
                collected = worker.run_one()
                evaluated = matches.run_one()
                if collected or evaluated:
                    continue
            except OperationalError:
                write_event("operation.maintenance.failed", level="WARNING", outcome="failed",
                            error_code="COLLECTION_STORAGE_UNAVAILABLE")
            except ApplicationError as error:
                if error.code != "STORAGE_NOT_ACTIVATED":
                    raise
            sleep(POLL)
    except KeyboardInterrupt:
        return 0
    finally:
        done.set()


def main():
    args = parser().parse_args()
    db = Database.from_environment()
    files = os.environ.get("FOUNDARY_FILES_DIR", ".local/admin-files")
    migrations = os.environ.get("FOUNDARY_MIGRATIONS_DIR", "migrations/admin")
    try:
        manifest = json.loads(args.unavailable_manifest.read_text()) if args.unavailable_manifest else None
        if args.command == "provider-worker":
            return run_provider_worker(db, migrations)
        if args.command == "collection-worker":
            return run_collection_worker(db, migrations)
        if args.command == "migrate":
            migrate(db, migrations)
            result = {"migrated": True}
        elif args.command in ("backup", "restore"):
            if args.directory is None:
                parser().error("--directory обязателен")
            result = (backup if args.command == "backup" else restore)(db, files, args.directory)
        else:
            client = clickhouse_client()
            try:
                source = ClickHouseSource(client)
                if args.command == "cutover":
                    result = cutover(db, source, args.expected_report_hash, source_quiesced=args.confirm_source_quiesced, manifest=manifest)
                else:
                    data = source.read()
                    if args.command == "analyze":
                        result = analyze(data, manifest)[0]
                    elif args.command == "copy":
                        result = copy_rows(db, data, manifest=manifest)
                        materialize_documents(db, data)
                    else:
                        result = verify(db, data, manifest)
                    # Повторное чтение обнаруживает изменение источника во время команды.
                    if analyze(source.read())[0]["source_hash"] != result["source_hash"]:
                        raise ApplicationError("SOURCE_CHANGED", "Источник изменился во время переноса; переключение запрещено.", 409)
            finally:
                client.close()
        if args.report:
            with args.report.open("x") as stream:
                stream.write(canonical(result) + "\n")
        print(canonical(result))
        if result.get("issues") or result.get("verified") is False:
            return 1
        return 0
    except ApplicationError as error:
        print(canonical({"code": error.code, "message": error.message}), file=sys.stderr)
        return 1
    except Exception as error:
        # Не выводим DSN, исходные строки, stderr libpq и персональные данные.
        print(canonical({"code": "STORAGE_COMMAND_FAILED", "type": type(error).__name__, "message": "Команда не завершена. Проверьте готовность сервисов и параметры окружения."}), file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
