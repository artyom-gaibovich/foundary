"""Согласованная копия PostgreSQL и файлового тома с проверяемым манифестом."""

import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import re
from psycopg.conninfo import conninfo_to_dict
from foundary.common import ApplicationError, canonical, checksum
from foundary.files.infrastructure.local import read_verified, safe_file
from foundary.storage.postgres import WRITE_LOCK


def pg_environment(dsn):
    result = dict(os.environ)
    names = {"host": "PGHOST", "port": "PGPORT", "user": "PGUSER", "password": "PGPASSWORD", "dbname": "PGDATABASE", "sslmode": "PGSSLMODE", "connect_timeout": "PGCONNECT_TIMEOUT"}
    for key, value in conninfo_to_dict(dsn).items():
        if key not in names:
            raise ApplicationError("BACKUP_CONNECTION_INVALID", "Неподдержанный параметр подключения резервного копирования.")
        result[names[key]] = value
    return result


def digest_file(path):
    with Path(path).open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def pg_command(args, db):
    result = subprocess.run(args, env=pg_environment(db.dsn), capture_output=True)
    if result.returncode:
        # stderr утилиты может содержать параметры подключения; в отчёт не переносится.
        raise ApplicationError("BACKUP_DATABASE_FAILED", "Утилита PostgreSQL завершилась с ошибкой; проверьте доступ и версию клиента.", 503)


def postgres_major(conn):
    return int(conn.execute("SHOW server_version_num").fetchone()["server_version_num"]) // 10000


def require_client_major(server_major):
    result = subprocess.run(["pg_dump", "--version"], capture_output=True, text=True)
    match = re.search(r"PostgreSQL\) (\d+)\.", result.stdout)
    if result.returncode or not match or int(match.group(1)) != server_major:
        raise ApplicationError("BACKUP_CLIENT_VERSION_MISMATCH", "Major-версия pg_dump должна совпадать с PostgreSQL.", 503)


def backup(db, files_root, destination):
    destination = Path(destination)
    destination.mkdir(parents=True, exist_ok=False)
    (destination / "files").mkdir()
    with db.connection() as conn:
        conn.execute("SELECT pg_advisory_xact_lock(%s)", (WRITE_LOCK,))
        major = postgres_major(conn)
        require_client_major(major)
        snapshot = conn.execute("SELECT pg_export_snapshot() AS id").fetchone()["id"]
        rows = conn.execute("SELECT artifact_id,relative_path,byte_size,checksum FROM file_artifacts ORDER BY artifact_id").fetchall()
        entries = []
        for row in rows:
            content = read_verified(Path(files_root), row)
            (destination / "files" / row["relative_path"]).write_bytes(content)
            entries.append({"artifact_id": str(row["artifact_id"]), "relative_path": row["relative_path"], "byte_size": row["byte_size"], "checksum": row["checksum"]})
        pg_command(["pg_dump", "--format=custom", "--no-owner", "--no-acl", "--snapshot=" + snapshot, "--file=" + str(destination / "database.dump")], db)
        manifest = {"format_version": "1.0", "postgres_major": major, "database_checksum": digest_file(destination / "database.dump"), "files": entries}
        manifest["checksum"] = checksum(manifest)
        (destination / "manifest.json").write_text(canonical(manifest) + "\n")
    return {"files": len(entries), "manifest_checksum": manifest["checksum"]}


def validate_bundle(source):
    source = Path(source)
    manifest = json.loads((source / "manifest.json").read_text())
    digest = manifest.pop("checksum")
    if digest != checksum(manifest) or manifest["format_version"] != "1.0":
        raise ApplicationError("BACKUP_MANIFEST_MISMATCH", "Манифест резервной копии повреждён.")
    if digest_file(source / "database.dump") != manifest["database_checksum"]:
        raise ApplicationError("BACKUP_DATABASE_MISMATCH", "База не соответствует манифесту резервной копии.")
    for row in manifest["files"]:
        read_verified(source / "files", row)
    if {p.name for p in (source / "files").iterdir()} != {r["relative_path"] for r in manifest["files"]}:
        raise ApplicationError("BACKUP_FILES_MISMATCH", "Набор файлов не соответствует манифесту.")
    manifest["checksum"] = digest
    return manifest


def restore(db, files_root, source):
    source, files_root = Path(source), Path(files_root)
    manifest = validate_bundle(source)
    with db.connection() as conn:
        conn.execute("SELECT pg_advisory_xact_lock(%s)", (WRITE_LOCK,))
        if postgres_major(conn) != manifest["postgres_major"]:
            raise ApplicationError("RESTORE_DATABASE_VERSION_MISMATCH", "Для восстановления нужна PostgreSQL той же major-версии.", 409)
        count = conn.execute("SELECT count(*) AS n FROM information_schema.tables WHERE table_schema='public'").fetchone()["n"]
        if count or (files_root.exists() and any(files_root.iterdir())):
            raise ApplicationError("RESTORE_TARGET_NOT_EMPTY", "Восстановление разрешено только в отдельную пустую базу и пустой каталог.", 409)
        files_root.mkdir(parents=True, exist_ok=True)
        for row in manifest["files"]:
            shutil.copyfile(source / "files" / row["relative_path"], safe_file(files_root, row["relative_path"]))
        pg_command(["pg_restore", "--single-transaction", "--exit-on-error", "--no-owner", "--no-acl", "--dbname=" + pg_environment(db.dsn).get("PGDATABASE", ""), str(source / "database.dump")], db)
    with db.connection() as conn:
        rows = conn.execute("SELECT artifact_id,relative_path,byte_size,checksum FROM file_artifacts ORDER BY artifact_id").fetchall()
    actual = [{**r, "artifact_id": str(r["artifact_id"])} for r in rows]
    if actual != manifest["files"]:
        raise ApplicationError("RESTORE_MANIFEST_MISMATCH", "Восстановленная база и файлы расходятся.")
    for row in rows:
        read_verified(files_root, row)
    return {"files": len(rows), "manifest_checksum": manifest["checksum"]}
