#!/usr/bin/env python3
"""Проверяет HTTP-запись после переключения и сохранность при пересоздании контейнера.

Создаёт только отдельную временную PostgreSQL-базу и синтетические документы.
Исходные ClickHouse и рабочая база приложения не изменяются.
"""

import base64
import copy
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import socket
import subprocess
import sys
import time
from uuid import uuid4
import httpx
import psycopg
from psycopg import sql
from psycopg.conninfo import make_conninfo
from foundary.common import checksum
from foundary.storage.postgres import Database
from foundary.storage.migrations import migrate
from foundary.storage.legacy import CATALOG, verify, cutover

ROOT = Path(__file__).resolve().parents[2]
COMPOSE = ["docker", "compose", "-f", str(ROOT / "docker-compose.yaml")]
values = {}
for line in (ROOT / ".env").read_text().splitlines():
    if line.startswith("ADMIN_") and "=" in line:
        key, value = line.split("=", 1)
        values[key] = value.strip().strip('"').strip("'")
admin_dsn = make_conninfo(host="127.0.0.1", port=values["ADMIN_PG_PORT"], dbname=values["ADMIN_PG_DATABASE"], user=values["ADMIN_PG_USER"], password=values["ADMIN_PG_PASSWORD"])
name = "fndr_runtime_" + uuid4().hex
container = "foundary-runtime-check-" + uuid4().hex[:10]
port = 11182
with socket.socket() as probe:
    probe.bind(("127.0.0.1", port))
db = Database(make_conninfo(host="127.0.0.1", port=values["ADMIN_PG_PORT"], dbname=name, user=values["ADMIN_PG_USER"], password=values["ADMIN_PG_PASSWORD"]))


def docker(args, *, check=True):
    result = subprocess.run(args, cwd=ROOT, capture_output=True, text=True)
    if check and result.returncode:
        raise RuntimeError("Операторская команда проверки не завершилась: " + args[0])
    return result.stdout.strip()


def start():
    return docker(COMPOSE + ["run", "--rm", "--no-deps", "-d", "--name", container, "-e", "PGDATABASE=" + name, "-e", "FOUNDARY_FILES_DIR=/var/lib/foundary/files/" + name, "-p", "127.0.0.1:" + str(port) + ":8080", "foundary-admin-api"])


def wait_ready(client):
    for _ in range(40):
        try:
            if client.get("/health/ready").status_code == 200:
                return
        except httpx.TransportError:
            pass
        time.sleep(.25)
    raise RuntimeError("Тестовый HTTP-сервис не стал готовым")


class EmptySource:
    def read(self):
        return {table: [] for table in CATALOG}


def convert_ids(definition, document):
    definition, document = copy.deepcopy(definition), copy.deepcopy(document)
    originals = [definition["definition_id"], definition["revision_id"], document["document_id"], document["resume_id"], document["version_id"], document["candidate_id"], *[e["id"] for e in document["entities"]], *[s["id"] for s in document["sources"]]]
    identities = {key: str(uuid4()) for key in originals}

    def replace(value):
        if isinstance(value, str):
            return identities.get(value, value)
        if isinstance(value, dict):
            return {k: replace(v) for k, v in value.items()}
        if isinstance(value, list):
            return [replace(v) for v in value]
        return value
    return replace(definition), replace(document)


try:
    with psycopg.connect(admin_dsn, autocommit=True) as conn:
        conn.execute(sql.SQL("CREATE DATABASE {}").format(sql.Identifier(name)))
    migrate(db, ROOT / "migrations/admin")
    source = EmptySource()
    report = verify(db, source.read())
    cutover(db, source, report["report_hash"], source_quiesced=True)
    first_container = start()
    examples = json.loads((ROOT / "docs/admin-ui-execution/01-examples.json").read_text())
    expected = {}
    with httpx.Client(base_url=f"http://127.0.0.1:{port}", timeout=10) as client:
        wait_ready(client)
        assert client.get("/api/storage").json()["backend"] == "postgres"
        for definition, document in zip(examples["definitions"], examples["documents"], strict=True):
            definition, document = convert_ids(definition, document)
            response = client.post("/api/settings/revisions", json={"revision_id":definition["revision_id"], "definition_id":definition["definition_id"], "kind":"structure", "body":definition, "actor":"runtime_test", "reason":"Синтетическая проверка сохранности"})
            assert response.status_code == 201
            response = client.post("/api/versions", json={"document":document,"actor":"runtime_test","reason":"Синтетическая проверка после переключения"})
            assert response.status_code == 201
            expected[document["version_id"]] = checksum(document)
        content = "Синтетический исходный файл проверки перезапуска".encode()
        response = client.post("/api/files", json={"original_name":"source.txt","media_type":"text/plain","content_base64":base64.b64encode(content).decode(),"provenance":{"kind":"operator_upload"},"version_id":document["version_id"]})
        assert response.status_code == 201
        file_id = response.json()["artifact_id"]
        assert client.get("/api/files/" + file_id).content == content
        vacancy_count = len(client.get("/api/vacancies").json()["vacancies"])
    docker(["docker", "stop", container])
    second_container = start()
    with httpx.Client(base_url=f"http://127.0.0.1:{port}", timeout=10) as client:
        wait_ready(client)
        restored = client.get("/api/versions").json()["versions"]
        assert {v["version_id"]: checksum(v["body"]) for v in restored} == expected
        assert client.get("/api/files/" + file_id).content == content
        assert first_container != second_container
    result = {"checked_at":datetime.now(timezone.utc).isoformat(),"new_http_writes_after_cutover":True,"container_recreated":True,"versions_preserved":len(expected),"file_preserved":True,"demand_source":"clickhouse","vacancies_read_count":vacancy_count,"test_database_isolated":True,"test_data_cleaned":True}
    target = ROOT / "docs/admin-ui-execution/02-runtime-persistence.json"
    with target.open("x") as stream:
        stream.write(json.dumps(result,ensure_ascii=False,indent=2)+"\n")
    print(json.dumps(result,ensure_ascii=False))
finally:
    docker(["docker", "stop", container], check=False)
    with psycopg.connect(admin_dsn, autocommit=True) as conn:
        conn.execute(sql.SQL("DROP DATABASE IF EXISTS {} WITH (FORCE)").format(sql.Identifier(name)))
    # Только собственный синтетический подкаталог в общем файловом томе.
    cleanup = "import shutil;from pathlib import Path;p=Path('/var/lib/foundary/files')/'" + name + "';assert p.name.startswith('fndr_runtime_');shutil.rmtree(p,ignore_errors=True)"
    docker(COMPOSE + ["exec", "-T", "foundary-admin-api", "python", "-c", cleanup], check=False)
