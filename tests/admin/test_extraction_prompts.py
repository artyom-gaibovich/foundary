"""Редакции промптов, их привязки и сохранённые входы извлечения."""

from contextlib import nullcontext
import json
from types import SimpleNamespace

from fastapi.testclient import TestClient
import pytest

from foundary.common import ApplicationError, new_id
from foundary.demand.application.collection_extraction import DirectionExtraction, VacancyExtraction
from foundary.demand.application.manual_extraction import ManualExtractionWorker
from foundary.demand.domain.workspace import vacancy_record
from foundary.runtime.api import create_app
from foundary.runtime.bootstrap import build_services

DEMAND = "/api/demand"
PROMPTS = DEMAND + "/extraction-prompts"
CONNECTION = {"name": "Тестовая модель", "model": "test", "adapter_type": "openai_compatible_chat"}
CREATED_AT = "2026-12-01T10:00:00+00:00"
LEGACY = {"id": 21, "name": "Исторический", "model": "test", "prompt_text": "Начальная инструкция",
          "created_at": CREATED_AT}
CARD = {"vacancy_id": "101", "title": "Backend Go", "description": "Опыт Go", "key_skills": "Go",
        "experience": "between1And3", "published_at": None, "updated_at": CREATED_AT}


@pytest.fixture
def workspace_api(db, tmp_path, monkeypatch):
    services = build_services(db, tmp_path)
    vacancies = services.demand.vacancies
    summary = {key: LEGACY[key] for key in ("id", "name", "model")}
    monkeypatch.setattr(vacancies, "catalog", lambda: {"collection_queries": [], "prompts": [summary]})
    monkeypatch.setattr(vacancies, "prompt", lambda key: LEGACY if key == LEGACY["id"] else None)
    monkeypatch.setattr(vacancies, "prompt_id_exists", lambda key: key in {LEGACY["id"], 2147483648})
    monkeypatch.setattr(services.manual_extraction, "read_cards", lambda keys: {key: CARD for key in keys})
    monkeypatch.setattr(services.manual_extraction, "freeze_connection", lambda _: CONNECTION)
    app = create_app(services, readiness=lambda: None, storage_status=lambda: {})
    with TestClient(app, raise_server_exceptions=False) as client:
        yield services, client


def checked(response):
    assert response.is_success, response.text
    return response.json()


def add_prompt(client, name, text):
    return checked(client.post(PROMPTS, json={"name": name, "prompt_text": text}))


def test_prompt_catalog_and_atomic_removal_keep_saved_criteria(db, workspace_api, monkeypatch):
    services, client = workspace_api
    path = PROMPTS + "/21"
    original = checked(client.get(path))
    assert services.demand.prompt(21) == LEGACY
    assert checked(client.get(DEMAND + "/catalog"))["prompts"][0]["id"] == 21
    assert client.post(PROMPTS, json={"name": " ", "prompt_text": "x"}).status_code == 422
    assert client.post(PROMPTS, json={"name": "x", "prompt_text": "\n\t"}).status_code == 422
    other = add_prompt(client, "Другая инструкция", "Только требования")
    assert 2147483648 < other["id"] <= 4294967295
    assert add_prompt(client, "Новая инструкция", "Требования")["id"] != other["id"]

    settings = {"name": "Backend Go", "prompt_id": 21, "search_query": "Go", "auto_extract": True}
    selected = checked(client.post(DEMAND + "/selections", json=settings))
    unaffected = checked(client.post(DEMAND + "/selections", json={**settings, "name": "Другой отбор", "prompt_id": other["id"]}))
    revised_body = {"name": "Серверные вакансии", "prompt_text": "Только Go\nТолько PostgreSQL", "revision": original["revision"]}
    revised = checked(client.put(path, json=revised_body))
    assert revised["id"] == 21 and revised["revision"] != original["revision"]
    assert client.put(path, json=revised_body).json()["code"] == "DEMAND_PROMPT_CONFLICT"
    detail = checked(client.get(path))
    assert detail["prompt_text"] == revised_body["prompt_text"]
    assert detail["affected_selections"] == [{"selection_id": selected["selection_id"], "name": selected["name"], "auto_extract": True}]

    with db.connection() as conn:
        conn.execute("ALTER TABLE demand_selections ADD CONSTRAINT test_auto_extract CHECK ((body->>'auto_extract')::boolean)")
    assert client.delete(path).status_code == 503
    assert checked(client.get(path)) == detail
    with db.connection() as conn:
        conn.execute("ALTER TABLE demand_selections DROP CONSTRAINT test_auto_extract")

    assert client.delete(path, params={"revision": detail["revision"]}).status_code == 204
    assert all(prompt["id"] != 21 for prompt in checked(client.get(DEMAND + "/catalog"))["prompts"])
    historical = checked(client.get(path))
    assert historical["deleted"] and historical["prompt_text"] == revised_body["prompt_text"]
    selection_path = DEMAND + "/selections/" + selected["selection_id"]
    updated = checked(client.get(selection_path))
    assert updated["revision"] == selected["revision"] + 1
    assert updated["body"] == {**selected["body"], "auto_extract": False}
    assert checked(client.get(DEMAND + "/selections/" + unaffected["selection_id"])) == unaffected
    assert client.put(selection_path, json={**settings, "revision": updated["revision"]}).json()["code"] == "DEMAND_PROMPT_UNAVAILABLE"
    assert client.post(DEMAND + "/selections", json={**settings, "name": "Новый отбор", "auto_extract": False}).status_code == 409
    assert checked(client.put(selection_path, json={**settings, "revision": updated["revision"], "auto_extract": False}))["body"] == updated["body"]

    row = vacancy_record("clickhouse", "1", "101", "Backend Go", None, None, {"requirements": "Go"},
                         extraction={"id": 1, "prompt_id": 21, "prompt_name": "Исторический", "model": None})
    monkeypatch.setattr(services.demand.vacancies, "sample", lambda _: ([row], 1))
    sample = checked(client.post(DEMAND + "/workspaces/sample", json={"prompt_id": 21}))
    [vacancy] = sample["body"]["vacancies"]
    assert vacancy["fields"]["requirements"] == "Go"
    assert vacancy["extraction"]["prompt_name"] == revised_body["name"]


def test_manual_confirmation_checks_revision_and_retries_snapshot_after_deletion(workspace_api, monkeypatch):
    services, client = workspace_api
    row = vacancy_record("clickhouse", "1", "101", "Backend Go", None, None, {"key_skills": "Go"})
    monkeypatch.setattr(services.demand.vacancies, "sample", lambda _: ([row], 1))
    workspace = checked(client.post(DEMAND + "/workspaces/sample", json={}))
    path = DEMAND + f"/workspaces/{workspace['workspace_id']}/extractions"
    original = checked(client.get(PROMPTS + "/21"))
    revised = checked(client.put(PROMPTS + "/21", json={"name": "Backend Go", "prompt_text": "Вторая редакция",
                                                         "revision": original["revision"]}))
    request = {"revision": workspace["revision"], "vacancy_keys": ["1"], "prompt_id": 21,
               "connection_id": new_id(), "run_id": new_id(), "prompt_revision": original["revision"]}
    assert client.post(path, json=request).json()["code"] == "DEMAND_PROMPT_CONFLICT"
    assert checked(client.get(path))["runs"] == []
    request["prompt_revision"] = revised["revision"]
    queued = checked(client.post(path, json=request))
    run_path = path + "/" + queued["run_id"]
    calls = []

    def generate(_, system, prompt):
        calls.append(json.loads(prompt)["instruction"])
        if len(calls) == 1:
            raise ApplicationError("EXECUTOR_FAILED", "Тестовый сбой модели.")
        return json.dumps({"requirements": "Go", "responsibilities": "Разработка", "nice_to_have": None})

    published = []
    catalog = SimpleNamespace(prepare_extractions=lambda: None, save_extraction=lambda *item: published.append(item) or True)
    worker = ManualExtractionWorker(services.manual_extraction.store, VacancyExtraction(services.collection, generate),
                                    SimpleNamespace(connection=lambda: nullcontext(catalog)))
    assert worker.run_one()
    assert checked(client.get(run_path))["state"] == "failed"
    assert client.delete(PROMPTS + "/21").status_code == 204
    assert checked(client.post(path, json=request)) == queued
    assert client.post(path, json={**request, "run_id": new_id()}).json()["code"] == "DEMAND_PROMPT_UNAVAILABLE"
    assert client.post(run_path + "/retry").status_code == 202
    assert worker.run_one()
    assert calls == ["Вторая редакция", "Вторая редакция"]
    assert published[0][1] == 21 and published[0][2]["requirements"] == "Go"
    assert checked(client.get(run_path))["prompt_name"] == "Backend Go"
    assert checked(client.get(run_path))["state"] == "succeeded"


def test_auto_extraction_plans_current_revision_and_keeps_existing_plan(workspace_api):
    services, client = workspace_api
    other = add_prompt(client, "Другие вакансии", "Другая инструкция")
    selections = [checked(client.post(DEMAND + "/selections", json={"name": name, "prompt_id": prompt_id, "auto_extract": True}))
                  for name, prompt_id in [("Backend", 21), ("Fullstack", other["id"])]]
    store = services.collection
    planned = []
    fail = False

    def generate(_, system, prompt):
        text = json.loads(prompt)["instruction"]
        planned.append(text)
        if fail and text == LEGACY["prompt_text"]:
            raise ApplicationError("EXECUTOR_FAILED", "Тестовый сбой модели.")
        return json.dumps({"requirements": text, "responsibilities": None, "nice_to_have": None})

    extraction = DirectionExtraction(store, services.demand.selection, services.demand.active_prompt,
                                     lambda _: CONNECTION, generate)
    catalog = SimpleNamespace(save_extraction=lambda *_: True)

    def stage_run():
        queued = store.enqueue(settings={"query": "Go", "selection_ids": [item["selection_id"] for item in selections],
                                         "connection_id": new_id()})
        run = store.claim()
        assert run["run_id"] == queued["run_id"]
        store.stage_card(run["run_id"], "101", CARD, "new", None, 0)
        return run

    original = checked(client.get(PROMPTS + "/21"))
    prior = stage_run()
    fail = True
    with pytest.raises(ApplicationError) as rejected:
        extraction.run(prior, catalog)
    store.finish(prior["run_id"], rejected.value)
    fail = False
    checked(client.put(PROMPTS + "/21", json={"name": "Новая редакция", "prompt_text": "Новые требования",
                                               "revision": original["revision"]}))
    recent = stage_run()
    extraction.run(recent, catalog)
    store.finish(recent["run_id"])
    assert sorted(planned[:2]) == sorted(["Начальная инструкция", "Другая инструкция"])
    assert planned[2:] == ["Новые требования"]

    assert client.delete(PROMPTS + "/21").status_code == 204
    store.retry(prior["run_id"])
    retried = store.claim()
    assert retried["run_id"] == prior["run_id"]
    extraction.run(retried, catalog)
    store.finish(retried["run_id"])
    assert planned[-1] == "Начальная инструкция"

    after_removal = stage_run()
    extraction.run(after_removal, catalog)
    [retained] = store.run(after_removal["run_id"])["extractions"]
    assert str(retained["selection_id"]) == selections[1]["selection_id"]
