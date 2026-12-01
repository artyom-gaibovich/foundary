"""Очередь и каталог сбора с контролируемыми ответами hh.ru и модели."""

from contextlib import nullcontext
from dataclasses import replace
from datetime import datetime, time, timezone
import json
import os
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

from fastapi.testclient import TestClient
import pytest

from foundary.common import ApplicationError, new_id
from foundary.demand.application.collection import VacancyCollectionWorker
from foundary.demand.application.collection_extraction import DirectionExtraction
from foundary.demand.domain.collection import next_collection_at
from foundary.demand.domain.workspace import VacancyFilters
from foundary.demand.infrastructure.clickhouse import ClickHouseVacancyReader, clickhouse_client
from foundary.demand.infrastructure.collection_catalog import ClickHouseCollectionCatalog, CollectionCatalogSession
from foundary.demand.infrastructure.collection_hh import HhCollectionSession, HhCollectionSource
from foundary.demand.infrastructure.collection_store import PostgresCollectionStore
from foundary.runs.infrastructure.model_provider import OpenAIChatProvider
from foundary.runtime.api import create_app
from foundary.runtime.bootstrap import build_manual_extraction_worker, build_services
from foundary.runtime_logging import LOGGER, provider_call

UTC = timezone.utc
ROOT = Path(__file__).resolve().parents[2]
SETTINGS = {"query": "Node.js", "area": "", "experience": "", "period_days": 30,
            "selection_ids": [], "connection_id": None}


def test_daily_schedule_across_dst():
    assert next_collection_at(datetime(2026, 3, 29, 0, 0, tzinfo=UTC), time(2, 30), "Europe/Berlin") == (
        datetime(2026, 3, 29, 1, 30, tzinfo=UTC)
    )
    assert next_collection_at(datetime(2026, 10, 25, 0, 31, tzinfo=UTC), time(2, 30), "Europe/Berlin") == (
        datetime(2026, 10, 26, 1, 30, tzinfo=UTC)
    )


def test_queue_manual_scheduled_once_and_recovery(db):
    store = PostgresCollectionStore(db)
    job = store.save_job("Node.js", SETTINGS, time(9), "Europe/Moscow", True)
    manual = store.enqueue(job_id=job["job_id"])
    assert store.jobs()[0]["next_at"] == job["next_at"]
    with pytest.raises(ApplicationError, match="активный запуск"):
        store.enqueue(job_id=job["job_id"])
    once = store.enqueue(settings=SETTINGS | {"area": "1"})
    assert store.run(once["run_id"])["settings"]["area"] == "1"
    with store.worker_lock() as acquired:
        assert acquired
        with store.worker_lock() as second:
            assert not second
        first = store.claim()
        assert first["run_id"] == manual["run_id"]
    with store.worker_lock() as acquired:
        assert acquired
        recovered = store.claim()
        assert recovered["run_id"] == first["run_id"]
        assert recovered["attempts"] == 2
        store.finish(first["run_id"])
        assert store.claim(now=job["next_at"])["run_id"] == once["run_id"]
        store.finish(once["run_id"])
        scheduled = store.claim(now=job["next_at"])
    assert scheduled["trigger"] == "scheduled"
    assert store.jobs()[0]["next_at"] > job["next_at"]


def test_hh_pages_and_timestamp():
    requested = []

    class Source(HhCollectionSession):
        def _read(self, path, projection, params=None):
            requested.append((path, params))
            if params:
                return {"found": 101, "ids": [params["page"] + 1], "search_session_id": "search",
                        "next_page": 1 if params["page"] == 0 else None}
            return {"id": 1, "title": "Backend Node.js", "description": "<p>Node.js</p><p>PostgreSQL</p>",
                    "key_skills": ["Node.js"], "published_at": "2026-11-23T00:00:00+0300",
                    "area": 1, "experience": "between3And6",
                    "archived": False}

    source = Source(None)
    settings = SETTINGS | {"area": "1", "experience": "between3And6"}
    assert source.search(settings) == ["1", "2"]
    assert [params["page"] for _, params in requested] == [0, 1]
    assert requested[0][1] == {
        "text": "Node.js", "search_period": 30, "items_on_page": 100, "order_by": "publication_time",
        "area": "1", "experience": "between3And6", "page": 0,
    }
    assert requested[1][1]["search_session_id"] == "search"
    card = source.card("1")
    assert card["published_at"] == "2026-11-22T21:00:00+00:00"
    assert card["description"] == "Node.js\nPostgreSQL"
    assert card["area"] == "1" and card["experience"] == "between3And6"
    assert card["archived"] is False


def test_hh_missing_session_is_reported_on_first_request(tmp_path):
    with HhCollectionSource(tmp_path / "missing.json").session() as source:
        with pytest.raises(ApplicationError, match="make hh-login") as failure:
            source.search(SETTINGS)
    assert failure.value.code == "HH_COLLECTION_AUTH_REQUIRED"


def test_hh_collection_accepts_regional_site_and_rejects_expired_session(monkeypatch):
    monkeypatch.setattr("foundary.demand.infrastructure.collection_hh.sleep", lambda _: None)
    class Page:
        url = "https://spb.hh.ru/search/vacancy"
        signed_in = True

        def goto(self, url, **_):
            assert url.startswith("https://hh.ru/search/vacancy?")
            return SimpleNamespace(status=200, ok=True)

        def evaluate(self, _):
            return {"signedIn": self.signed_in, "data": {"found": 0, "ids": [], "next_page": None}}

    page = Page()
    source = HhCollectionSession(lambda: page)
    assert source.search(SETTINGS) == []
    page.signed_in = False
    with pytest.raises(ApplicationError, match="make hh-login") as failure:
        source.search(SETTINGS)
    assert failure.value.code == "HH_COLLECTION_AUTH_REQUIRED"


def test_hh_collection_reloads_incomplete_page(monkeypatch):
    monkeypatch.setattr("foundary.demand.infrastructure.collection_hh.sleep", lambda _: None)
    page = Mock(url="https://hh.ru/search/vacancy")
    page.goto.return_value = SimpleNamespace(status=200, ok=True)
    page.evaluate.side_effect = [
        {"signedIn": True, "data": None},
        {"signedIn": True, "data": {"found": 0, "ids": [], "next_page": None}},
    ]
    assert HhCollectionSession(lambda: page).search(SETTINGS) == []
    assert page.goto.call_count == 2


def test_hh_collection_stops_for_captcha_even_with_http_200():
    page = Mock(url="https://spb.hh.ru/account/captcha")
    page.goto.return_value = SimpleNamespace(status=200, ok=True)
    with pytest.raises(ApplicationError, match="пройдите проверку") as failure:
        HhCollectionSession(lambda: page).card("123")
    assert failure.value.code == "HH_COLLECTION_CAPTCHA_REQUIRED"
    assert page.goto.call_count == 1
    page.evaluate.assert_not_called()


def test_hh_collection_spaces_page_requests(monkeypatch):
    clock = Mock(side_effect=[100, 100, 100.25, 103])
    wait = Mock()
    monkeypatch.setattr("foundary.demand.infrastructure.collection_hh.monotonic", clock)
    monkeypatch.setattr("foundary.demand.infrastructure.collection_hh.sleep", wait)
    page = Mock(url="https://hh.ru/search/vacancy")
    page.goto.return_value = SimpleNamespace(status=200, ok=True)
    page.evaluate.return_value = {"signedIn": True, "data": {"found": 0, "ids": [], "next_page": None}}
    source = HhCollectionSession(lambda: page)
    assert source.search(SETTINGS) == []
    assert source.search(SETTINGS) == []
    wait.assert_called_once_with(2.75)


@pytest.fixture
def catalog(monkeypatch):
    url_port = os.environ.get("FOUNDARY_TEST_COLLECTION_CH_PORT")
    if not url_port:
        pytest.skip("Требуется отдельный ClickHouse через FOUNDARY_TEST_COLLECTION_CH_PORT")
    monkeypatch.setenv("FOUNDARY_CH_PORT", url_port)
    monkeypatch.setenv("FOUNDARY_CH_HOST", "127.0.0.1")
    monkeypatch.setenv("CLICKHOUSE_USER", "foundary")
    monkeypatch.setenv("CLICKHOUSE_PASSWORD", "collection-test")
    client = clickhouse_client(writable=True)
    tables = ("vacancies", "vacancy_extractions", "prompts")
    try:
        script = (ROOT / "migrations/sql/Version20261003120001_create_database_hh.sql").read_text()
        sql = "\n".join(line for line in script.splitlines() if not line.startswith("--"))
        for command in sql.split(";\n"):
            if command.strip():
                client.command(command.strip().removesuffix(";"))
        for table in tables:
            assert client.query(f"SELECT count() FROM hh.{table}").first_row[0] == 0, "Укажите пустой тестовый каталог."
        try:
            yield client
        finally:
            for table in tables:
                client.command(f"TRUNCATE TABLE hh.{table}")
    finally:
        client.close()


class SampleSource:
    def __init__(self):
        self.ids = ["101", "202"]
        self.description = "Node.js и React"
        self.card_calls = []

    def session(self):
        return nullcontext(self)

    def search(self, settings):
        return self.ids

    def card(self, hh_id):
        self.card_calls.append(hh_id)
        if hh_id == "303":
            raise ApplicationError("HH_VACANCY_UNAVAILABLE", "Карточка удалена.")
        return {
            "title": "Backend Node.js React", "url": f"https://hh.ru/vacancy/{hh_id}", "employer": "Команда",
            "description": self.description, "key_skills": "Node.js, React", "salary": None,
            "experience": "between3And6", "area": "1", "archived": False if hh_id == "101" else None,
            "published_at": datetime.now(UTC).replace(microsecond=0).isoformat() if hh_id == "101" else None,
        }


def test_collection_api_catalog_and_direction_resume(db, catalog, tmp_path, monkeypatch):
    connection = {"adapter_type": "openai_compatible_chat", "model": "test"}
    services = replace(build_services(db, tmp_path), collection_connection=lambda _: connection)
    api = TestClient(create_app(services, readiness=lambda: None, storage_status=lambda: {}))
    source = SampleSource()
    # Проверяем присоединение к ключу, уже использованному старой загрузкой.
    catalog.insert("hh.vacancies", [[42, "101", "Прежний заголовок"]], column_names=["id", "vacancy_id", "title"])
    catalog.insert("hh.prompts", [[21, "extract", "Backend", "Только сервер"], [22, "extract", "Fullstack", "Включи React"]],
                   column_names=["id", "type", "name", "prompt_text"])
    selections = []
    for name, prompt in [("Backend", 21), ("Fullstack", 22)]:
        response = api.post("/api/demand/selections", json={
            "name": name, "search_query": "nodejs", "prompt_id": prompt, "auto_extract": True,
        })
        assert response.status_code == 201, response.text
        selections.append(response.json()["selection_id"])
    model_calls = []

    def generate(_, system, prompt):
        model_calls.append(json.loads(prompt)["instruction"])
        return json.dumps({"requirements": model_calls[-1], "responsibilities": None, "nice_to_have": None})

    prefix = "/api/vacancy-collection"
    settings = SETTINGS | {"selection_ids": selections, "connection_id": new_id()}
    job_response = api.post(prefix + "/jobs", json={"name": "Node.js", "settings": settings, "enabled": True})
    assert job_response.status_code == 201, job_response.text
    job = job_response.json()
    queued = api.post(prefix + f"/jobs/{job['job_id']}/run")
    assert queued.status_code == 202, queued.text
    first = queued.json()["run_id"]
    assert api.get(prefix + "/jobs").json()["jobs"][0]["next_at"] == job["next_at"]

    store = services.collection
    extraction = DirectionExtraction(store, services.demand.selection, services.demand.prompt, lambda _: connection, generate)
    worker = VacancyCollectionWorker(store, source, ClickHouseCollectionCatalog(), extraction)
    save_card = CollectionCatalogSession.save_card
    save_extraction = CollectionCatalogSession.save_extraction

    def interrupted(session, *args):
        save_card(session, *args)
        raise KeyboardInterrupt()

    monkeypatch.setattr(CollectionCatalogSession, "save_card", interrupted)
    with pytest.raises(KeyboardInterrupt):
        worker.run_one()
    monkeypatch.setattr(CollectionCatalogSession, "save_card", save_card)

    def unavailable(session, card_id, prompt_id, *args):
        if prompt_id == 22:
            raise ApplicationError("COLLECTION_EXTRACTION_WRITE_FAILED", "Недоступна запись.")
        return save_extraction(session, card_id, prompt_id, *args)

    monkeypatch.setattr(CollectionCatalogSession, "save_extraction", unavailable)
    assert worker.run_one()
    info = api.get(prefix + f"/runs/{first}").json()
    assert info["collection_state"] == "succeeded" and info["state"] == "failed"
    assert (info["new"], info["updated"], info["unchanged"]) == (1, 1, 0)
    assert info["correlation_id"] == queued.json()["correlation_id"]
    assert sorted(item["state"] for item in info["extractions"]) == ["failed", "failed", "succeeded", "succeeded"]
    assert len(model_calls) == 2
    assert source.card_calls == ["101", "202"]

    monkeypatch.setattr(CollectionCatalogSession, "save_extraction", save_extraction)
    assert api.post(prefix + f"/runs/{first}/retry").status_code == 202
    assert worker.run_one()
    assert len(model_calls) == 2
    assert api.get(prefix + f"/runs/{first}").json()["state"] == "succeeded"
    second = api.post(prefix + "/runs", json=settings | {"query": "React"}).json()["run_id"]
    assert worker.run_one()
    assert store.sample_card_ids(first) == store.sample_card_ids(second) == (42, 43)
    assert len(model_calls) == 2

    reader = ClickHouseVacancyReader(store.sample_card_ids)
    for prompt, value in [(21, "Только сервер"), (22, "Включи React")]:
        rows, matched = reader.sample(VacancyFilters(prompt_id=prompt, collection_run_id=first, publication_days=None))
        assert matched == 2
        assert [row["fields"]["requirements"] for row in rows] == [value, value]
        assert rows[0]["published_at"] and rows[1]["published_at"] is None
        assert rows[0]["archived"] is False and rows[1]["archived"] is None
    sample = api.post(prefix + f"/runs/{first}/sample")
    assert sample.status_code == 201, sample.text
    assert sample.json()["body"]["matched_count"] == 2

    catalog.insert("hh.prompts", [[21, "extract", "Backend", "Новая инструкция"]],
                   column_names=["id", "type", "name", "prompt_text"])
    assert api.post(prefix + "/runs", json=settings).status_code == 202
    assert worker.run_one()
    assert model_calls[-1] == "Новая инструкция"
    assert len(model_calls) == 3

    source.ids = ["101", "303"]
    source.description = "Новая версия текста"
    updated = api.post(prefix + "/runs", json=settings)
    assert updated.status_code == 202
    assert worker.run_one()
    assert len(model_calls) == 5
    info = api.get(prefix + "/runs/" + updated.json()["run_id"]).json()
    assert info["unavailable_ids"] == ["303"]
    assert info["state"] == "succeeded"


def test_manual_extraction_workflow(db, catalog, tmp_path, monkeypatch, caplog):
    def checked(response):
        assert response.is_success, response.text
        return response.json()

    master = tmp_path / "master.key"
    master.write_bytes(os.urandom(32))
    master.chmod(0o600)
    monkeypatch.setenv("FOUNDARY_MASTER_KEY_FILE", str(master))

    def save_prompt(text):
        catalog.insert("hh.prompts", [[21, "extract", "Backend", text]],
                       column_names=["id", "type", "name", "prompt_text"])

    save_prompt("Исходный промпт")
    catalog.insert("hh.vacancies", [[i, str(i + 100), f"Вакансия {i}", f"Описание {i}", "Docker"] for i in range(1, 5)],
                   column_names=["id", "vacancy_id", "title", "description", "key_skills"])
    catalog.insert("hh.vacancy_extractions", [[1, 21, 1, "Прежний текст"]],
                   column_names=["id", "prompt_id", "vacancy_id", "requirements"])

    calls = []
    bad = {("Исходный промпт", "Вакансия 2"), ("Отложенный промпт", "Вакансия 1")}

    def generate(_provider, connection, _system, payload):
        data = json.loads(payload)
        key = (data["instruction"], data["vacancy"]["title"])
        calls.append((*key, connection["model"]))
        with provider_call("openai-compatible") as exchange:
            exchange.status = 200
            if key in bad:
                return '{"invalid": true}'
            return json.dumps({"requirements": "Kubernetes " + connection["model"] + " " + key[0],
                               "responsibilities": "Поддержка сервисов", "nice_to_have": None})

    monkeypatch.setattr(OpenAIChatProvider, "generate", generate)
    caplog.set_level("INFO", logger=LOGGER.name)
    services = build_services(db, tmp_path)
    client = TestClient(create_app(services, readiness=lambda: None, storage_status=lambda: {}))
    connection_input = {"name": "Тестовая модель", "adapter_type": "openai_compatible_chat", "model": "model-one",
                        "endpoint": "http://127.0.0.1:11099/v1/chat/completions", "new_key": "synthetic-extraction-key"}
    connection = checked(client.post("/api/connections", json=connection_input))
    demand = "/api/demand"
    selection_input = {"name": "Backend", "prompt_id": 21, "sources": ["requirements", "key_skills"], "min_df": 1}
    selection = checked(client.post(demand + "/selections", json=selection_input))
    workspace_id = selection["selection_id"]
    selection_path = demand + "/selections/" + workspace_id
    workspace_path = demand + "/workspaces/" + workspace_id
    path = workspace_path + "/extractions"
    sample = checked(client.post(selection_path + "/sample", json={"selection_revision": 1, "workspace_revision": 0}))
    workspace = checked(client.put(workspace_path + "/vacancies", json={
        "revision": sample["revision"], "vacancy_keys": ["2"], "included": False,
    }))
    original = checked(client.post(workspace_path + "/snapshot", json={"revision": workspace["revision"]}))
    request = {"revision": workspace["revision"], "vacancy_keys": ["1", "2", "3"], "prompt_id": 21,
               "connection_id": connection["connection_id"], "run_id": new_id()}
    assert client.post(path, json=request | {"revision": 1}).json()["code"] == "DEMAND_REVISION_CONFLICT"
    assert client.post(path, json=request | {"vacancy_keys": ["1", "999"]}).json()["code"] == "DEMAND_VACANCY_NOT_FOUND"
    assert client.post(path, json=request | {"connection_id": new_id()}).status_code == 404
    assert checked(client.get(path))["runs"] == []
    queued = client.post(path, json=request)
    run = checked(queued)
    detail_path = path + "/" + run["run_id"]
    assert run["correlation_id"] == queued.headers["X-Correlation-ID"]
    assert checked(client.post(path, json=request | {"vacancy_keys": ["3", "2", "1"]})) == run
    assert client.post(path, json=request | {"vacancy_keys": ["1"]}).status_code == 409
    assert [item["vacancy_key"] for item in checked(client.get(detail_path))["items"]] == ["1", "2", "3"]

    original_save = CollectionCatalogSession.save_extraction

    def interrupt_after_write(session, card_id, *args):
        original_save(session, card_id, *args)
        raise KeyboardInterrupt()

    worker = build_manual_extraction_worker(db)
    with monkeypatch.context() as patch:
        patch.setattr(CollectionCatalogSession, "save_extraction", interrupt_after_write)
        with pytest.raises(KeyboardInterrupt):
            worker.run_one()
    assert checked(client.get(detail_path))["state"] == "running"

    def fail_write(session, card_id, *args):
        if card_id == 3:
            raise ApplicationError("COLLECTION_EXTRACTION_WRITE_FAILED", "Тестовый сбой записи.", 503)
        return original_save(session, card_id, *args)

    with monkeypatch.context() as patch:
        patch.setattr(CollectionCatalogSession, "save_extraction", fail_write)
        assert build_manual_extraction_worker(db).run_one()
    failed = checked(client.get(detail_path))
    assert failed["state"] == "failed" and failed["attempts"] == 2
    assert [item["error_code"] for item in failed["items"]] == [None, "COLLECTION_EXTRACTION_INVALID", "COLLECTION_EXTRACTION_WRITE_FAILED"]
    assert len(calls) == 3

    bad.remove(("Исходный промпт", "Вакансия 2"))
    retry = client.post(detail_path + "/retry")
    assert retry.status_code == 202
    assert worker.run_one()
    assert len(calls) == 4 and calls[-1][1] == "Вакансия 2"
    assert checked(client.get(detail_path))["succeeded"] == 3
    event_fields = [record.runtime_event for record in caplog.records if hasattr(record, "runtime_event")]
    assert any(event.get("run_id") == run["run_id"] and event["event"] == "provider.request.completed"
               and event["correlation_id"] == run["correlation_id"] for event in event_fields)
    assert any(event.get("request_correlation_id") == retry.headers["X-Correlation-ID"] for event in event_fields)
    assert not any(value in json.dumps(event_fields, ensure_ascii=False)
                   for value in ("Исходный промпт", "Описание 2", connection_input["new_key"]))

    repeated = checked(client.post(path, json=request | {"run_id": new_id()}))
    assert worker.run_one()
    assert len(calls) == 4
    assert checked(client.get(path + "/" + repeated["run_id"]))["succeeded"] == 3

    recalculated = checked(client.post(selection_path + "/sample", json={
        "selection_revision": 1, "workspace_revision": workspace["revision"],
    }))
    assert recalculated["body"]["excluded_vacancies"] == ["2"]
    assert [row["key"] for row in recalculated["body"]["vacancies"] if row["extraction"]] == ["3", "2", "1"]
    extract = next(row for row in recalculated["body"]["vacancies"] if row["key"] == "1")
    assert extract["fields"]["responsibilities"] == "Поддержка сервисов" and extract["fields"]["nice_to_have"] is None
    term = next(term for term in recalculated["body"]["terms"] if term["term"] == "kubernetes")
    assert set(term["origins"][0]["vacancy_keys"]) == {"1", "3"}
    new_snapshot = checked(client.post(workspace_path + "/snapshot", json={"revision": recalculated["revision"]}))
    assert new_snapshot["checksum"] != original["checksum"]
    assert checked(client.get(demand + "/snapshots/" + original["snapshot_id"])) == original
    options = checked(client.get("/api/adaptations/inputs", params={"demand_id": new_snapshot["snapshot_id"]}))
    assert options["demand"][0]["snapshot_id"] == new_snapshot["snapshot_id"]

    single = request | {"revision": recalculated["revision"], "vacancy_keys": ["1"]}
    save_prompt("Отложенный промпт")
    older = checked(client.post(path, json=single | {"run_id": new_id()}))
    assert worker.run_one()
    save_prompt("Новая инструкция")
    checked(client.post(path, json=single | {"run_id": new_id()}))
    assert worker.run_one()
    checked(client.put("/api/connections/" + connection["connection_id"], json=(connection_input | {
        "model": "model-two", "new_key": None, "expected_revision": connection["revision_id"],
    })))
    checked(client.post(path, json=single | {"run_id": new_id()}))
    assert worker.run_one()
    bad.clear()
    older_path = path + "/" + older["run_id"]
    checked(client.post(older_path + "/retry"))
    assert worker.run_one()
    assert checked(client.get(older_path))["superseded"] == 1
    [latest], _ = services.demand.vacancies.sample(VacancyFilters(prompt_id=21), vacancy_id="101")
    assert latest["fields"]["requirements"] == "Kubernetes model-two Новая инструкция"

    checked(client.put(selection_path, json=selection_input | {"revision": 1, "search_query": "Docker"}))
    assert client.post(path, json=single | {"run_id": new_id()}).json()["code"] == "DEMAND_SELECTION_CONFLICT"
