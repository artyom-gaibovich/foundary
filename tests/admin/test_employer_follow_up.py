"""Письмо и отказ через HTTP, очередь и историю принятой версии."""

import json

from fastapi.testclient import TestClient
import pytest

from foundary.common import ApplicationError, canonical, new_id
from foundary.runs.application.model_context import model_prompt
from foundary.runs.domain.connection import CODEX
from foundary.runtime.api import create_app
from foundary.runtime.bootstrap import build_services

AUDIT = {"actor": "local_operator", "reason": "Проверка работы с работодателем"}
WORKER = new_id()


def applied(response):
    assert response.is_success, response.json()
    return response.json()


@pytest.fixture
def workflow(db, tmp_path, contracts):
    services = build_services(db, tmp_path)
    app = create_app(services, readiness=lambda: None, storage_status=lambda: {})
    client = TestClient(app)
    definition, document = contracts[0]
    applied(client.post("/api/settings/revisions", json={
        "definition_id": definition["definition_id"], "revision_id": definition["revision_id"],
        "kind": "structure", "body": definition, **AUDIT,
    }))
    applied(client.post("/api/versions", json={"document": document, **AUDIT}))
    connection = applied(client.post("/api/connections", json={
        "name": "Проверочный исполнитель", "adapter_type": CODEX, "model": "fixture-model",
    }))
    vacancy = applied(client.post("/api/demand/workspaces/sample", json={
        "source": "text", "value": "Вакансия разработчика. Требуются Python и PostgreSQL.",
    }))
    demand = applied(client.post(f"/api/demand/workspaces/{vacancy['workspace_id']}/snapshot",
                                 json={"revision": vacancy["revision"]}))
    body = {"connection_id": connection["connection_id"], "demand_id": demand["snapshot_id"],
            "vacancy_key": demand["body"]["vacancies"][0]["key"]}
    services.runner_writer.pulse(WORKER, "ready", ("fixture-model",))
    return client, services.runner_queue, document, body


def test_letter_uses_selected_executor_and_stays_with_original_version(workflow):
    client, queue, version, inputs = workflow
    path = f"/api/versions/{version['version_id']}/employer"
    body = {**inputs, "kind": "cover_letter", "request_id": new_id()}
    launch = applied(client.post(path, json=body))
    assert launch == applied(client.post(path, json=body))
    operation = launch["operation_id"]
    lease = queue.claim(WORKER, ("cover_letter",))
    assert json.loads(lease.snapshot_json)["executor"]["model"] == "fixture-model"
    ctx = json.loads(model_prompt(lease))
    assert ctx["source_document"]["version_id"] == version["version_id"]
    assert ctx["demand"]["snapshot_id"] == inputs["demand_id"]
    queue.start(lease.authority)
    result_id = queue.complete(lease.authority, canonical({
        "kind": "cover_letter", "payload": {"text": "Черновик письма", "references": []}, "warnings": [],
    }))
    [draft] = applied(client.get(path))["history"]
    assert draft["result"]["text"] == "Черновик письма"
    assert draft["letter"] is None and draft["status"] == "waiting_decision"
    letter = {"result_id": result_id, "expected_revision": 0, "text": "Исправленная версия письма"}
    edit_path = f"/api/employer/{operation}/letter"
    assert applied(client.put(edit_path, json=letter)) == {"revision": 1}
    assert applied(client.put(edit_path, json=letter)) == {"revision": 1}
    assert client.put(edit_path, json={**letter, "text": "Конфликт"}).status_code == 409
    new_version = {**version, "version_id": new_id()}
    applied(client.post("/api/versions", json={"document": new_version, "parent_version_id": version["version_id"], **AUDIT}))
    assert applied(client.get(f"/api/versions/{new_version['version_id']}/employer"))["history"] == []
    [saved] = applied(client.get(path))["history"]
    assert saved["letter"] == letter["text"] and saved["version_id"] == version["version_id"]
    assert saved["demand_id"] == inputs["demand_id"] and saved["status"] == "succeeded"
    assert queue.claim(WORKER, ("cover_letter",)) is None


@pytest.mark.parametrize("reported", [False, True])
def test_rejection_keeps_original_and_checks_quotes(workflow, reported):
    client, queue, version, inputs = workflow
    reason = "Ищем человека с опытом PostgreSQL."
    message = "Благодарим за отклик.\n" + (reason if reported else "Мы продолжим с другим кандидатом.")
    path = f"/api/versions/{version['version_id']}/employer"
    applied(client.post(path, json={**inputs, "kind": "rejection_analysis", "request_id": new_id(), "message": message}))
    lease = queue.claim(WORKER, ("rejection_analysis",))
    queue.start(lease.authority)
    payload = {"gaps": ["В резюме нет подтверждения работы с PostgreSQL."],
               "hypotheses": [{"text": "Могло не хватить опыта.", "basis": "Вакансия указывает PostgreSQL."}]}
    with pytest.raises(ApplicationError, match="Цитата причины"):
        queue.complete(lease.authority, canonical({
            "kind": "rejection_analysis", "payload": {**payload, "quotes": ["Модель придумала ответ"]}, "warnings": [],
        }))
    payload["quotes"] = [reason] if reported else []
    queue.complete(lease.authority, canonical({"kind": "rejection_analysis", "payload": payload, "warnings": []}))
    [saved] = applied(client.get(path))["history"]
    assert saved["message"] == message
    assert saved["result"] == payload
