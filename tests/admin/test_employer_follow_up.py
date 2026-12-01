"""Письмо и отказ через HTTP, очередь и историю принятой версии."""

import json
from contextlib import nullcontext
from io import BytesIO
from types import SimpleNamespace
from urllib.error import HTTPError, URLError
from unittest.mock import Mock

from fastapi.testclient import TestClient
import pytest

from foundary.common import ApplicationError, canonical, new_id
from foundary.demand.infrastructure import hh
from foundary.demand.infrastructure.collection_hh import HhCollectionSource
from foundary.runs.infrastructure import execution_logging
from foundary.runs.application.model_context import model_prompt
from foundary.runs.domain.connection import CODEX
from foundary.runs.infrastructure.execution import PostgresOperationCommands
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
    assert applied(client.get(f"/api/employer/cover-letter/{operation}")) == draft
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


def test_quick_letter_freezes_preview_and_uses_shared_history(workflow, monkeypatch):
    client, queue, version, inputs = workflow
    requests = []

    class VacancyResponse(BytesIO):
        status = 200

    class Opener:
        def open(self, request, timeout):
            requests.append(request.full_url)
            return VacancyResponse(json.dumps({
                "id": "1234", "name": "Разработчик", "employer": {"name": "Компания"},
                "description": "<p>Работа с Python.</p><p>PostgreSQL.</p>",
                "key_skills": [{"name": "Python"}],
            }).encode())

    monkeypatch.setattr(hh, "build_opener", lambda *_: Opener())
    preview_path = "/api/employer/cover-letter/preview"
    invalid = client.post(preview_path, json={"url": "https://example.org/vacancy/1234"})
    assert invalid.status_code == 422 and invalid.json()["code"] == "VACANCY_URL_INVALID"
    assert requests == []
    preview = applied(client.post(preview_path, json={"url": "https://spb.hh.ru/vacancy/1234/?from=search"}))["vacancy"]
    assert requests == ["https://api.hh.ru/vacancies/1234"]
    assert preview["url"] == "https://spb.hh.ru/vacancy/1234"
    assert preview["description"] == "Работа с Python.\nPostgreSQL."

    path = f"/api/versions/{version['version_id']}/employer"
    body = {"request_id": new_id(), "connection_id": inputs["connection_id"], "vacancy": preview}
    response = client.post(f"{path}/cover-letter", json=body)
    operation = applied(response)["operation_id"]
    assert applied(client.post(f"{path}/cover-letter", json=body)) == {"operation_id": operation}
    conflict = client.post(f"{path}/cover-letter", json={**body, "vacancy": {**preview, "title": "Другая"}})
    assert conflict.status_code == 409
    assert requests == ["https://api.hh.ru/vacancies/1234"]

    lease = queue.claim(WORKER, ("cover_letter",))
    assert lease.correlation_id == response.headers["X-Correlation-ID"]
    context = json.loads(model_prompt(lease))
    assert context["source_document"]["version_id"] == version["version_id"]
    assert context["demand"]["snapshot_id"] is None
    assert context["demand"]["vacancy"]["fields"]["description"] == preview["description"]
    queue.start(lease.authority)
    result = queue.complete(lease.authority, canonical({
        "kind": "cover_letter", "payload": {"text": "Черновик", "references": []}, "warnings": [],
    }))
    applied(client.put(f"/api/employer/{operation}/letter", json={
        "result_id": result, "expected_revision": 0, "text": "Письмо после правки",
    }))
    [saved] = applied(client.get(path))["history"]
    assert saved["demand_id"] is None and saved["letter"] == "Письмо после правки"
    assert saved["vacancy"]["url"] == preview["url"]
    assert applied(client.get(f"/api/employer/cover-letter/{operation}")) == saved
    assert queue.claim(WORKER, ("cover_letter",)) is None


@pytest.mark.parametrize("api_status, signed_in, has_card, browser_timeout", [
    (403, True, True, False), (403, False, True, False), (403, False, False, False),
    (None, True, True, False), (503, True, True, False), (200, True, True, False),
    (403, True, True, True),
])
def test_quick_letter_preview_uses_saved_session_when_api_fails(
    workflow, monkeypatch, api_status, signed_in, has_card, browser_timeout,
):
    client, _, _, _ = workflow

    class UnavailableVacancy:
        def open(self, request, timeout):
            if api_status is None:
                raise URLError(TimeoutError())
            if api_status == 200:
                response = BytesIO(b"invalid response")
                response.status = 200
                return response
            raise HTTPError(request.full_url, api_status, "Unavailable", {}, None)

    page = Mock(url="https://hh.ru/vacancy/139972348")
    page.goto.return_value = SimpleNamespace(status=200, ok=True)
    if browser_timeout:
        page.goto.side_effect = [TimeoutError(), page.goto.return_value]
        monkeypatch.setattr("foundary.demand.infrastructure.collection_hh.sleep", lambda _: None)
    page.evaluate.return_value = {"signedIn": signed_in, "data": {
        "id": 139972348, "title": "ML Engineer", "description": "<p>Требуется Python.</p>",
        "employer": "Компания", "key_skills": ["Python"], "experience": "between1And3",
    } if has_card else None}
    monkeypatch.setattr(hh, "build_opener", lambda *_: UnavailableVacancy())
    monkeypatch.setattr(HhCollectionSource, "_open_page", lambda _: nullcontext(page))
    response = client.post("/api/employer/cover-letter/preview", json={
        "url": "https://spb.hh.ru/vacancy/139972348?query=ML+Engineer&hhtmFrom=vacancy_search_list",
    })
    if has_card:
        assert applied(response)["vacancy"] == {
            "source": "url", "url": "https://spb.hh.ru/vacancy/139972348", "title": "ML Engineer",
            "description": "Требуется Python.", "employer": "Компания", "key_skills": "Python",
            "experience": "between1And3",
        }
    else:
        assert response.status_code == 422
        assert "make hh-login" in response.json()["message"]
        assert "Вставьте текст вакансии" in response.json()["message"]
    assert page.goto.call_count == (2 if browser_timeout else 1)
    assert page.goto.call_args.args == ("https://hh.ru/vacancy/139972348",)


def test_quick_letter_fallback_and_rolled_back_launch(workflow, monkeypatch):
    client, queue, version, inputs = workflow

    class MissingVacancy:
        def open(self, request, timeout):
            raise HTTPError(request.full_url, 404, "Not Found", {}, None)

    monkeypatch.setattr(hh, "build_opener", lambda *_: MissingVacancy())
    url = "https://hh.ru/vacancy/4321"
    unavailable = client.post("/api/employer/cover-letter/preview", json={"url": url})
    assert unavailable.status_code == 422 and unavailable.json()["code"] == "VACANCY_URL_UNAVAILABLE"
    assert "Вставьте текст вакансии" in unavailable.json()["message"]
    path = f"/api/versions/{version['version_id']}/employer"
    body = {"request_id": new_id(), "connection_id": inputs["connection_id"],
            "vacancy": {"source": "text", "description": "Требуется Go.", "url": url}}

    events = []
    monkeypatch.setattr(execution_logging, "write_event", lambda event, **fields: events.append(event))
    prepare = PostgresOperationCommands.prepare

    def reject_after_preparing(self, operation):
        prepare(self, operation)
        raise ApplicationError("TEST_ROLLBACK", "Сбой сохранения.")

    # Сбой пишущего адаптера после постановки имитирует откат внешней транзакции.
    with monkeypatch.context() as patch:
        patch.setattr(PostgresOperationCommands, "prepare", reject_after_preparing)
        failed = client.post(f"{path}/cover-letter", json=body)
        assert failed.json()["code"] == "TEST_ROLLBACK"
        assert events == []
        assert applied(client.get(path))["history"] == []
        assert queue.claim(WORKER, ("cover_letter",)) is None

    applied(client.post(f"{path}/cover-letter", json=body))
    assert events == ["operation.queued"]
    lease = queue.claim(WORKER, ("cover_letter",))
    vacancy = json.loads(lease.snapshot_json)["demand"]["vacancy"]
    assert (vacancy["source"], vacancy["fields"]["description"], vacancy["url"]) == ("text", "Требуется Go.", url)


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
