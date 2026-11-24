"""Общая база двух процессов и выпуск результата через публичные операции админки."""

from copy import deepcopy
from io import BytesIO
import os

import clickhouse_connect
from docx import Document
from pypdf import PdfReader
import pytest

from foundary.common import checksum, new_id
from foundary.demand.infrastructure.clickhouse import clickhouse_client
from foundary.resumes.infrastructure.postgres import PostgresVersionReader
from foundary.runtime.bootstrap import build_services
from foundary.storage.legacy import CATALOG, ClickHouseSource, copy_rows, verify
from foundary.storage.legacy_resume import materialize_documents
from foundary.storage.migrations import migrate
from test_domain import legacy_fixture
from test_profession_design import approve, decide, payload, send, started
from test_resume_import import (
    accept_adaptation, adaptation_decision, client_for, import_flow, prepare_adaptation, setup_adaptation,
)
from test_settings import profession, rule


def body(response):
    assert response.is_success, response.text
    return response.json()


@pytest.mark.parametrize("example,title", [(0, "Разработка ПО"), (1, "Преподаватель")])
def test_approved_direction_flows_through_import_adaptation_and_export(db, tmp_path, contracts, import_flow, example, title):
    client, provider, worker, replies = import_flow
    path = started(client, title)
    assert not body(client.get("/api/versions"))["versions"]
    template = profession(*contracts[example])
    template["rules"].append(rule("SCOPE-001", scope={"profession": [template["structure"]["profession_key"]]}))
    operation, response = send(client, path, "Предложите направление с проверяемым примером.", provider)
    assert response.is_success, response.text
    replies.append(payload("Предложена структура с проверяемым примером.", template))
    assert worker.run_one()
    checked = body(client.post(path + "/check", json={"operation_id": operation}))
    assert checked["can_apply"] and checked["examples_checked"] == 1
    body(decide(client, operation))
    session = body(client.get(path))
    active = body(approve(client, path, session["workspace"]["latest"]["revision_id"]))["active"]
    assert not body(client.get("/api/versions"))["versions"]

    draft, _, request = setup_adaptation(import_flow, contracts[example],
                                         structure=(session["definition_id"], active["revision_id"]))
    assert draft["document"]["structure_revision_id"] == active["revision_id"]
    request["profile"] = "techie" if example == 0 else "balance"
    pending = prepare_adaptation(client, request)
    assert not worker.run_one()
    operation_path = f"/api/operations/{pending['operation_id']}"
    body(client.post(operation_path + "/decisions", json=adaptation_decision(pending, "approve")))
    generation = deepcopy(pending["stages"][0]["input"]["plan"]["generation_document"])
    findings = [{"rule_id": "CR-006", "status": "pass", "message": "Отражён подтверждённый опыт."}] if example == 0 else []
    replies.append({"document": generation, "changes": [], "findings": findings})
    assert worker.run_one()
    accepted = body(client.get(operation_path))
    assert not accepted["acceptance"]
    accept_adaptation(client, accepted)
    assert build_services(db, tmp_path / "files").deliver_acceptance_events.execute() == 1
    version_id = body(client.get(operation_path))["acceptance"]["version_id"]
    assert version_id != draft["draft_id"]

    with client_for(db, tmp_path / "files") as restarted:
        version = body(restarted.get(f"/api/versions/{version_id}"))
        assert version["parent_version_id"] == draft["draft_id"]
        assert version["body"]["entities"] == generation["entities"]
        base = f"/api/versions/{version_id}/exports"
        expected = "очереди" if example == 0 else next(item["values"]["name"] for item in generation["entities"] if item["type"] == "course")
        for name in ("markdown", "pdf", "docx"):
            artifact = body(restarted.post(f"{base}/{name}"))["artifact_id"]
            downloaded = restarted.get(f"{base}/{artifact}/download")
            assert downloaded.is_success, downloaded.text
            if name == "pdf":
                text = "\n".join(page.extract_text() for page in PdfReader(BytesIO(downloaded.content)).pages)
            elif name == "docx":
                text = "\n".join(p.text for p in Document(BytesIO(downloaded.content)).paragraphs)
            else:
                text = downloaded.content.decode()
            assert expected in text
        assert restarted.get(f"/api/versions/{new_id()}/exports/preview").status_code == 404


@pytest.fixture
def synthetic_clickhouse():
    if os.getenv("FOUNDARY_TEST_TRANSFER_CLICKHOUSE") != "1":
        pytest.skip("Нужен явно выделенный ClickHouse для проверки переноса")
    data = legacy_fixture()
    namespaces = ('resume', 'rules', 'analysis')
    with clickhouse_connect.get_client(
        host=os.environ["FOUNDARY_CH_HOST"], port=int(os.environ["FOUNDARY_CH_PORT"]),
        username=os.environ["CLICKHOUSE_USER"], password=os.environ["CLICKHOUSE_PASSWORD"],
    ) as writer:
        assert writer.query("SELECT count() FROM system.tables WHERE database IN ('resume','rules','analysis')").first_row == (0,)
        for namespace in namespaces:
            writer.command(f"CREATE DATABASE IF NOT EXISTS {namespace}")
        created = []
        try:
            for table, entry in CATALOG.items():
                names = list(entry["fields"])
                types = [entry["fields"][key].removeprefix("Nullable(").removesuffix(")") for key in names]
                numeric = {"UInt8", "UInt64", "Int32", "Float64", "Bool"}
                columns = [f"`{key}` Nullable({kind if kind in numeric else 'String'})"
                           for key, kind in zip(names, types, strict=True)]
                writer.command(f"CREATE TABLE {table} ({', '.join(columns)}) ENGINE=Memory")
                created.append(table)
                if data[table]:
                    writer.insert(table, [[row[key] for key in names] for row in data[table]], column_names=names)
            with clickhouse_client() as client:
                yield ClickHouseSource(client)
        finally:
            for table in reversed(created):
                writer.command(f"DROP TABLE {table} SYNC")


def test_transfer_twice_preserves_clickhouse_and_postgres(db, synthetic_clickhouse):
    records = synthetic_clickhouse.read()
    source_hash = checksum(records)
    for attempt in range(2):
        copy_rows(db, records)
        materialize_documents(db, records)
        migrate(db, "migrations/admin")
        report = verify(db, synthetic_clickhouse.read())
        assert report["verified"] and report["mapped_documents"] == 1
        versions = PostgresVersionReader(db).list()
        assert len(versions) == 1
        if attempt == 0:
            first_hash = report["report_hash"]
            first_version = versions[0]
        else:
            assert report["report_hash"] == first_hash and versions[0] == first_version
    assert synthetic_clickhouse.client.query("SELECT getSetting('readonly')").first_row == (1,)
    assert checksum(synthetic_clickhouse.read()) == source_hash
