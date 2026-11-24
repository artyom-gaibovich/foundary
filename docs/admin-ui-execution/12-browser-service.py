"""Изолированный API для проверки реального интерфейса с синтетическими данными."""

import argparse
from copy import deepcopy
import json
import os
from pathlib import Path
import sys
from tempfile import TemporaryDirectory

import psycopg
from psycopg import sql
from psycopg.conninfo import make_conninfo
import uvicorn

from foundary.common import Audit, canonical, checksum, new_id
from foundary.resumes.domain.version import create_version
from foundary.resumes.infrastructure.postgres import PostgresVersionWriter
from foundary.runs.infrastructure.model_provider import OpenAIChatProvider
from foundary.runtime.api import create_app
from foundary.runtime.bootstrap import build_provider_worker, build_services
from foundary.settings.domain.revision import SettingsRevision
from foundary.settings.infrastructure.postgres import PostgresSettingsWriter
from foundary.storage.migrations import migrate
from foundary.storage.postgres import Database

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tests/admin"))

from test_model_connections import save
from test_resume_import import client_for, prepare_adaptation, setup_adaptation


def fixtures(db, root):
    examples = json.loads((ROOT / "docs/admin-ui-execution/01-examples.json").read_text())
    definition, document = examples["definitions"][1], examples["documents"][1]
    keys = [definition["definition_id"], definition["revision_id"], document["document_id"], document["resume_id"],
            document["version_id"], document["candidate_id"], *[item["id"] for item in document["entities"]],
            *[item["id"] for item in document["sources"]]]
    ids = {key: new_id() for key in keys}

    def replace(value):
        if isinstance(value, str):
            return ids.get(value, value)
        if isinstance(value, dict):
            return {key: replace(child) for key, child in value.items()}
        if isinstance(value, list):
            return [replace(child) for child in value]
        return value

    definition, document = replace(definition), replace(document)
    short_document = deepcopy(document)
    labels = {"personal": "Общие сведения", "courses": "Курсы", "materials": "Учебные материалы",
              "qualifications": "Квалификации", "skills": "Навыки"}
    for section in definition["sections"]:
        section["label"] = labels[section["key"]]
    course = next(item for item in document["entities"] if item["type"] == "course")
    course["values"]["audience"] = ("Начало раздела. " + "Методика обучения, учебные задания и связи материалов. " * 240
                                    + "https://example.invalid/" + "длинныйадрес" * 26 + " Конец раздела.")
    audit = Audit("test", "Синтетическое резюме для браузерной приёмки")
    PostgresSettingsWriter(db).append(SettingsRevision(definition["revision_id"], definition["definition_id"],
        "profession", canonical(definition), checksum(definition), audit))
    PostgresVersionWriter(db).append(create_version(document, definition, audit))

    replies = []

    def respond(self, connection, instructions, prompt, deadline):
        return "OK" if prompt == "Ответь одним словом OK." else canonical(replies.pop(0))

    OpenAIChatProvider._request = respond
    client = client_for(db, root / "files")
    provider = save(client, "Синтетический исполнитель", "fixture-model", "http://127.0.0.1:19001/v1/chat/completions")
    flow = (client, provider, build_provider_worker(db, "browser-states"), replies)
    draft, _, request = setup_adaptation(flow, (definition, short_document))
    plan = prepare_adaptation(client, request)
    return {"export_version": document["version_id"], "imported_version": draft["draft_id"],
            "operation": plan["operation_id"], "provider": provider}


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--port", type=int, required=True)
    parser.add_argument("--fixture", type=Path, required=True)
    parser.add_argument("--empty", action="store_true")
    args = parser.parse_args()
    dsn = os.environ["FOUNDARY_TEST_DATABASE_URL"]
    name = "fndr_browser_" + new_id().replace("-", "")
    with psycopg.connect(dsn, autocommit=True) as admin:
        admin.execute(sql.SQL("CREATE DATABASE {}").format(sql.Identifier(name)))
    db = Database(make_conninfo(dsn, dbname=name))
    try:
        with TemporaryDirectory(prefix="fndr-e2e-browser-") as directory:
            root = Path(directory)
            key = root / "master.key"
            key.write_bytes(os.urandom(32))
            key.chmod(0o600)
            os.environ["FOUNDARY_MASTER_KEY_FILE"] = str(key)
            migrations = ROOT / "migrations/admin"
            migrate(db, migrations)
            with db.connection() as conn:
                conn.execute("UPDATE admin_runtime SET backend='postgres' WHERE singleton")
            fixture = {} if args.empty else fixtures(db, root)
            args.fixture.parent.mkdir(parents=True, exist_ok=True)
            args.fixture.write_text(canonical(fixture))
            app = create_app(build_services(db, root / "files"), readiness=lambda: db.ready(migrations),
                             storage_status=lambda: {"backend": "postgres"}, static_dir=ROOT / "frontend/dist")
            uvicorn.run(app, host="127.0.0.1", port=args.port, access_log=False)
    finally:
        with psycopg.connect(dsn, autocommit=True) as admin:
            admin.execute(sql.SQL("DROP DATABASE {} WITH (FORCE)").format(sql.Identifier(name)))


if __name__ == "__main__":
    main()
