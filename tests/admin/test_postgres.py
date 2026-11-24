"""Настоящие SQL/HTTP-проверки на отдельных базах, без изменения исходного ClickHouse."""

import copy
import json
import os
from pathlib import Path
import shutil
from uuid import uuid4
import pytest
import psycopg
from psycopg import sql
from psycopg.conninfo import conninfo_to_dict, make_conninfo
from fastapi.testclient import TestClient
from foundary.common import ApplicationError, canonical, checksum
from foundary.runtime.bootstrap import build_services
from foundary.runtime.api import create_app
from foundary.settings.application.revisions import SaveSettingsInput, ReadSettingsInput
from foundary.resumes.application.accept import AcceptInput
from foundary.resumes.application.read import ReadVersionInput
from foundary.runs.application.context import SaveSnapshotInput, SaveArtifactInput, ReadContextInput
from foundary.files.application.artifacts import SaveFileInput, ReadFileInput
from foundary.storage.postgres import Database
from foundary.storage.migrations import migrate
from foundary.storage.legacy import copy_rows, verify, cutover, analyze
from foundary.storage.legacy_resume import materialize_documents
from foundary.storage.backup import backup, restore, validate_bundle
from test_domain import snapshot_body, legacy_fixture


def save_structure(services, definition):
    return services.save_settings.execute(SaveSettingsInput(definition["revision_id"], definition["definition_id"], "structure", canonical(definition), "test", "Утверждение структуры"))


def test_versions_history_context_files_and_api(db, tmp_path, contracts):
    services = build_services(db, tmp_path / "files")
    for definition, document in contracts:
        save_structure(services, definition)
        services.accept_version.execute(AcceptInput(canonical(document), "test", "Принята исходная версия"))
        modified = copy.deepcopy(document)
        modified["version_id"] = str(uuid4())
        modified["entities"][0]["values"]["name"] = "Исправленное синтетическое имя"
        services.accept_version.execute(AcceptInput(canonical(modified), "test", "Явная правка", document["version_id"]))
        # Новое соединение и новая сборка приложения читают те же записи/идентификаторы.
        reread = build_services(Database(db.dsn), tmp_path / "files")
        old = json.loads(reread.read_versions.execute(ReadVersionInput(document["version_id"])).versions_json)[0]["body"]
        assert old == document
        changed = json.loads(reread.read_versions.execute(ReadVersionInput(modified["version_id"])).versions_json)[0]["body"]
        assert [e["id"] for e in old["entities"]] == [e["id"] for e in changed["entities"]]
        with pytest.raises(psycopg.errors.RaiseException):
            with db.connection() as conn:
                conn.execute("UPDATE resume_versions SET body='{}' WHERE version_id=%s", (document["version_id"],))
    definition, document = contracts[0]
    snapshot_id, operation_id = str(uuid4()), str(uuid4())
    original = snapshot_body(definition, document)
    saved = services.save_snapshot.execute(SaveSnapshotInput(snapshot_id, operation_id, canonical(original), "test", "Контекст запуска"))
    for kind in ("plan", "enrichment", "decision", "report", "result"):
        services.save_artifact.execute(SaveArtifactInput(str(uuid4()), snapshot_id, kind, canonical({"snapshot_hash":saved.checksum,"kind":kind,"value":"Сохранённое содержание"}), "test", "Этап"))
    new_definition = copy.deepcopy(definition)
    new_definition["revision_id"] = str(uuid4())
    new_definition["label"] = "Изменённая настройка"
    save_structure(services, new_definition)
    history = json.loads(services.read_settings.execute(ReadSettingsInput(definition["definition_id"], True)).content_json)
    assert len(history) == 2
    context = json.loads(services.read_context.execute(ReadContextInput(snapshot_id)).context_json)
    assert context["snapshot"]["body"] == original
    assert len(context["artifacts"]) == 5
    assert context["snapshot"]["checksum"] == saved.checksum
    source = services.save_file.execute(SaveFileInput("Исходный файл".encode(), "../../original.md", "text/markdown", '{"kind":"operator_upload"}', document["version_id"], snapshot_id))
    assert services.read_file.execute(ReadFileInput(source.artifact_id)).content == "Исходный файл".encode()
    api = create_app(services, readiness=lambda: db.ready("migrations/admin"), storage_status=lambda: {"backend":"postgres"})
    with TestClient(api) as client:
        assert client.get("/health/ready").json() == {"ready":True}
        assert len(client.get("/api/versions").json()["versions"]) == 4
        assert client.get("/api/files/" + source.artifact_id).content == "Исходный файл".encode()
        wrong = client.post("/api/settings/revisions", json={"revision_id":str(uuid4()),"definition_id":str(uuid4()),"kind":"structure","body":document,"actor":"test","reason":"Проверка ошибки"})
        assert wrong.status_code == 422
    (tmp_path / "files" / source.artifact_id).unlink()
    with pytest.raises(ApplicationError) as error:
        services.read_file.execute(ReadFileInput(source.artifact_id))
    assert error.value.code == "FILE_UNAVAILABLE"


def test_repeated_and_failed_migrations_keep_content_and_block_start(db, contracts, tmp_path):
    services = build_services(db, tmp_path / "files")
    definition, document = contracts[0]
    save_structure(services, definition)
    services.accept_version.execute(AcceptInput(canonical(document), "test", "Исходная версия"))
    migrate(db, "migrations/admin")
    assert json.loads(services.read_versions.execute(ReadVersionInput(document["version_id"])).versions_json)[0]["body"] == document
    directory = tmp_path / "migrations"
    shutil.copytree("migrations/admin", directory)
    (directory / "999_failure.sql").write_text("CREATE TABLE must_rollback (id int); SELECT nonexistent_column;")
    with pytest.raises(psycopg.errors.UndefinedColumn):
        migrate(db, directory)
    with db.connection() as conn:
        assert conn.execute("SELECT to_regclass('must_rollback') AS n").fetchone()["n"] is None
        assert conn.execute("SELECT count(*) AS n FROM resume_versions").fetchone()["n"] == 1
    with pytest.raises(ApplicationError, match="Обязательные миграции"):
        db.ready(directory)
    api = create_app(services, readiness=lambda: db.ready(directory), storage_status=lambda: {})
    with pytest.raises(ApplicationError):
        with TestClient(api):
            pass
    changed = tmp_path / "changed"
    shutil.copytree("migrations/admin", changed)
    with (changed / "001_application.sql").open("a") as stream:
        stream.write("\n-- Изменение применённой миграции запрещено\n")
    with pytest.raises(ApplicationError) as error:
        migrate(db, changed)
    assert error.value.code == "MIGRATION_CHECKSUM_MISMATCH"


class TestSource:
    __test__ = False

    def __init__(self, data):
        self.data = data

    def read(self):
        return copy.deepcopy(self.data)


def test_transfer_interrupt_repeat_loss_and_cutover(db):
    data = legacy_fixture()
    with db.connection() as conn:
        conn.execute("UPDATE admin_runtime SET backend='pending' WHERE singleton")
    with pytest.raises(ApplicationError) as error:
        copy_rows(db, data, stop_after=3)
    assert error.value.code == "TRANSFER_INTERRUPTED"
    copy_rows(db, data)
    materialize_documents(db, data)
    first = verify(db, data)
    assert first["verified"]
    with db.connection() as conn:
        ids = conn.execute("SELECT source_table,source_key,target_id FROM legacy_rows ORDER BY source_table,source_key").fetchall()
    copy_rows(db, data)
    materialize_documents(db, data)
    with db.connection() as conn:
        assert conn.execute("SELECT source_table,source_key,target_id FROM legacy_rows ORDER BY source_table,source_key").fetchall() == ids
    assert verify(db, data)["report_hash"] == first["report_hash"]
    changed = copy.deepcopy(data)
    changed["resume.resume"][0]["full_name"] = "Другой синтетический текст"
    assert not verify(db, changed)["verified"]
    with pytest.raises(ApplicationError) as error:
        cutover(db, TestSource(changed), first["report_hash"], source_quiesced=True)
    assert error.value.code == "CUTOVER_BLOCKED"
    with pytest.raises(ApplicationError) as error:
        cutover(db, TestSource(data), first["report_hash"])
    assert error.value.code == "SOURCE_NOT_QUIESCED"
    cutover(db, TestSource(data), first["report_hash"], source_quiesced=True)
    with db.connection() as conn:
        assert conn.execute("SELECT backend FROM admin_runtime").fetchone()["backend"] == "postgres"


def test_backup_restore_and_manifest_mismatch(db, contracts, tmp_path):
    if not shutil.which("pg_dump") or not shutil.which("pg_restore"):
        pytest.skip("Нужны реальные pg_dump/pg_restore")
    definition, document = contracts[1]
    services = build_services(db, tmp_path / "files")
    save_structure(services, definition)
    services.accept_version.execute(AcceptInput(canonical(document), "test", "Принят преподаватель"))
    child = copy.deepcopy(document)
    child["version_id"] = str(uuid4())
    child["entities"][0]["values"]["name"] += " — уточнено"
    services.accept_version.execute(AcceptInput(canonical(child), "test", "Уточнена редакция", document["version_id"]))
    original = services.save_file.execute(SaveFileInput(b"source-file", "source.txt", "text/plain", '{"kind":"operator_upload"}', document["version_id"]))
    exports = services.resume_import.exports
    exported = exports.issue(document["version_id"], "markdown")["artifact_id"]
    destination = tmp_path / "backup"
    report = backup(db, tmp_path / "files", destination)
    assert report["files"] == 2
    target_name = "fndr_restore_" + uuid4().hex
    with psycopg.connect(db.dsn, autocommit=True) as admin:
        admin.execute(sql.SQL("CREATE DATABASE {}").format(sql.Identifier(target_name)))
    params = conninfo_to_dict(db.dsn)
    params["dbname"] = target_name
    target = Database(make_conninfo(**params))
    try:
        restore(target, tmp_path / "restored", destination)
        target.ready("migrations/admin")
        restored = build_services(target, tmp_path / "restored")
        assert json.loads(restored.read_versions.execute(ReadVersionInput(document["version_id"])).versions_json)[0]["body"] == document
        current = json.loads(restored.read_versions.execute(ReadVersionInput(child["version_id"])).versions_json)[0]
        assert current["body"] == child and current["parent_version_id"] == document["version_id"]
        assert restored.read_file.execute(ReadFileInput(original.artifact_id)).content == b"source-file"
        restored_exports = restored.resume_import.exports
        assert str(restored_exports.list(document["version_id"])[0]["artifact_id"]) == exported
        assert restored_exports.download(document["version_id"], exported)[1] == exports.download(document["version_id"], exported)[1]
        with pytest.raises(ApplicationError) as error:
            restore(target, tmp_path / "restored", destination)
        assert error.value.code == "RESTORE_TARGET_NOT_EMPTY"
    finally:
        with psycopg.connect(db.dsn, autocommit=True) as admin:
            admin.execute(sql.SQL("DROP DATABASE {} WITH (FORCE)").format(sql.Identifier(target_name)))
    (destination / "files" / original.artifact_id).write_bytes(b"corrupted")
    with pytest.raises(ApplicationError):
        validate_bundle(destination)
