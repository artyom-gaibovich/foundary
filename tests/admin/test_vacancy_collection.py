"""Очередь и каталог сбора с контролируемыми ответами hh.ru и модели."""

from dataclasses import replace
from datetime import datetime, time, timezone
import json
import os
from pathlib import Path

from fastapi.testclient import TestClient
import pytest

from foundary.common import ApplicationError, new_id
from foundary.demand.application.collection import VacancyCollectionWorker
from foundary.demand.application.collection_extraction import DirectionExtraction
from foundary.demand.domain.collection import next_collection_at
from foundary.demand.domain.workspace import VacancyFilters
from foundary.demand.infrastructure.clickhouse import ClickHouseVacancyReader, clickhouse_client
from foundary.demand.infrastructure.collection_catalog import ClickHouseCollectionCatalog, CollectionCatalogSession
from foundary.demand.infrastructure.collection_hh import HhCollectionSource
from foundary.demand.infrastructure.collection_store import PostgresCollectionStore
from foundary.runtime.api import create_app
from foundary.runtime.bootstrap import build_services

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

    class Source(HhCollectionSource):
        def _get(self, path, params=None):
            requested.append((path, params))
            if params:
                return {"found": 101, "pages": 2, "items": [{"id": str(params["page"] + 1)}]}
            return {"id": "1", "name": "Backend Node.js", "description": "<p>Node.js</p><p>PostgreSQL</p>",
                    "key_skills": [{"name": "Node.js"}], "published_at": "2026-11-23T00:00:00+0300",
                    "archived": False}

    source = Source(None, None)
    settings = SETTINGS | {"area": "1", "experience": "between3And6"}
    assert source.search(settings) == ["1", "2"]
    assert [params["page"] for _, params in requested] == [0, 1]
    assert requested[0][1]["area"] == "1"
    card = source.card("1")
    assert card["published_at"] == "2026-11-22T21:00:00+00:00"
    assert card["description"] == "Node.js\nPostgreSQL"
    assert card["archived"] is False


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
    try:
        script = (ROOT / "migrations/sql/Version20261003120001_create_database_hh.sql").read_text()
        sql = "\n".join(line for line in script.splitlines() if not line.startswith("--"))
        for command in sql.split(";\n"):
            if command.strip():
                client.command(command.strip().removesuffix(";"))
        for table in ("vacancies", "vacancy_extractions", "prompts"):
            assert client.query(f"SELECT count() FROM hh.{table}").first_row[0] == 0, "Укажите пустой тестовый каталог."
        yield client
    finally:
        client.close()


class SampleSource:
    def __init__(self):
        self.ids = ["101", "202"]
        self.description = "Node.js и React"
        self.card_calls = []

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
