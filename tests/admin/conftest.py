"""Изолированные PostgreSQL-базы проверок; основное хранилище не изменяется."""

import copy
import json
import os
from pathlib import Path
from uuid import uuid4
import pytest
import psycopg
from psycopg import sql
from psycopg.conninfo import conninfo_to_dict, make_conninfo
from foundary.storage.postgres import Database
from foundary.storage.migrations import migrate

ROOT = Path(__file__).resolve().parents[2]


@pytest.fixture
def db():
    dsn = os.environ.get("FOUNDARY_TEST_DATABASE_URL")
    if not dsn:
        pytest.skip("Требуется отдельный PostgreSQL через FOUNDARY_TEST_DATABASE_URL")
    name = "fndr_test_" + uuid4().hex
    with psycopg.connect(dsn, autocommit=True) as admin:
        admin.execute(sql.SQL("CREATE DATABASE {}").format(sql.Identifier(name)))
    params = conninfo_to_dict(dsn)
    params["dbname"] = name
    database = Database(make_conninfo(**params))
    migrate(database, ROOT / "migrations/admin")
    with database.connection() as conn:
        conn.execute("UPDATE admin_runtime SET backend='postgres' WHERE singleton")
    yield database
    with psycopg.connect(dsn, autocommit=True) as admin:
        admin.execute(sql.SQL("DROP DATABASE {} WITH (FORCE)").format(sql.Identifier(name)))


@pytest.fixture
def contracts():
    examples = json.loads((ROOT / "docs/admin-ui-execution/01-examples.json").read_text())
    result = []
    for definition, document in zip(examples["definitions"], examples["documents"], strict=True):
        definition, document = copy.deepcopy(definition), copy.deepcopy(document)
        ids = {v: str(uuid4()) for v in [definition["definition_id"], definition["revision_id"], document["document_id"], document["resume_id"], document["version_id"], document["candidate_id"], *[e["id"] for e in document["entities"]], *[s["id"] for s in document["sources"]]]}

        def replace(value):
            if isinstance(value, str):
                return ids.get(value, value)
            if isinstance(value, dict):
                return {k: replace(v) for k, v in value.items()}
            if isinstance(value, list):
                return [replace(v) for v in value]
            return value

        result.append((replace(definition), replace(document)))
    return result
