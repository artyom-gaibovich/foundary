"""Частоты, выбор оператора и передача сохранённого спроса в операцию."""

import io
import json
import os
from urllib.error import HTTPError

import pytest
from fastapi.testclient import TestClient
from psycopg import DatabaseError

from foundary.common import ApplicationError, new_id
from foundary.demand.domain.workspace import FrequencyOptions, VacancyFilters, calculate, vacancy_record
from foundary.demand.infrastructure import clickhouse, hh
from foundary.runtime.api import create_app
from foundary.runtime.bootstrap import build_services

from test_domain import snapshot_body


def sample_row(key, fields, *, extracted=True):
    return vacancy_record("clickhouse", key, key, "Go инженер " + key, None, None, fields,
                          extraction={"id": int(key)} if extracted else None)


def test_frequency_counts_share_the_same_denominators_and_origins():
    first = sample_row("1", {"key_skills": "Go, Go", "requirements": "Сервисы, сервиса, PostgreSQL"})
    second = sample_row("2", {"key_skills": "Go, Docker"}, extracted=False)
    partial = sample_row("3", {"requirements": "ClickHouse, Go"})
    vacancies = [first, second, partial]
    options = FrequencyOptions(("key_skills", "requirements"), 1, 2)
    result = calculate(vacancies, set(), set(), options)
    terms = {item["term"]: item["origins"] for item in result["terms"]}
    assert result["field_counts"] == {
        "key_skills": {"denominator": 3, "filled": 2}, "requirements": {"denominator": 2, "filled": 2},
    }
    assert [(t["df"], t["df_pct"], t["vacancy_keys"]) for t in terms["go"]] == [
        (2, 66.7, ["1", "2"]), (1, 50.0, ["3"]),
    ]
    assert terms["сервис"][0]["tf"] == 2
    assert terms["сервис"][0]["tf_per_doc"] == 2
    assert "docker" in terms
    excluded = calculate(vacancies, {"2"}, {"go"}, options)
    assert next(item for item in excluded["terms"] if item["term"] == "go")["selected"] is False
    assert "docker" not in {item["term"] for item in excluded["terms"]}
    assert all("2" not in origin["vacancy_keys"] for item in excluded["terms"] for origin in item["origins"])
    assert {item["term"] for item in calculate(vacancies, set(), set(), FrequencyOptions(("requirements",), 2, 3))["terms"]} == set()
    assert not calculate([], set(), set(), options)["terms"]


def test_hh_point_url_success_and_unavailable(monkeypatch):
    reader = hh.HhVacancyReader()
    requests = []
    response = {"id": "12", "name": "Инженер", "description": "<p>API</p><ul><li>Go</li></ul>",
                "key_skills": [{"name": "PostgreSQL"}]}

    class Opener:
        def open(self, request, timeout):
            requests.append(request.full_url)
            if len(requests) == 2:
                raise HTTPError(request.full_url, 404, "Not Found", {}, None)
            return io.BytesIO(json.dumps(response).encode())

    monkeypatch.setattr(hh, "build_opener", lambda *_: Opener())
    row = reader.resolve("https://spb.hh.ru/vacancy/12?from=test")
    assert row["url"] == "https://spb.hh.ru/vacancy/12"
    assert row["quality"] == "unstructured" and not row["extraction"]
    assert row["fields"]["description"] == "API\nGo"
    assert row["fields"]["key_skills"] == "PostgreSQL"
    with pytest.raises(ApplicationError, match="удалена или недоступна"):
        reader.resolve("https://hh.ru/vacancy/23")
    with pytest.raises(ApplicationError, match="Укажите HTTPS-ссылку"):
        reader.resolve("https://hh.ru.example.invalid/vacancy/24")
    assert requests == ["https://api.hh.ru/vacancies/12", "https://api.hh.ru/vacancies/23"]


def test_clickhouse_unavailability_has_its_own_error(monkeypatch):
    def unavailable():
        raise clickhouse.ClickHouseError("test")

    monkeypatch.setattr(clickhouse, "clickhouse_client", unavailable)
    with pytest.raises(ApplicationError) as error:
        clickhouse.ClickHouseVacancyReader().sample(VacancyFilters())
    assert error.value.status == 503 and error.value.code == "DEMAND_SOURCE_UNAVAILABLE"


@pytest.mark.skipif(os.getenv("FOUNDARY_TEST_DEMAND_CLICKHOUSE") != "1",
                    reason="Нужен отдельный ClickHouse с набором проверки спроса")
def test_clickhouse_real_filters_and_extraction_selection():
    reader = clickhouse.ClickHouseVacancyReader()
    rows, matched = reader.sample(VacancyFilters(collection_query="Go разработчик",
                                                 experience=("between3And6",), limit=2))
    assert matched == 3
    assert [row["vacancy_id"] for row in rows] == ["103", "102"]
    assert rows[0]["quality"] == "missing" and rows[0]["extraction"] is None
    assert rows[1]["quality"] == "partial"
    assert rows[1]["fields"]["nice_to_have"] is None
    assert rows[1]["extraction"]["prompt_id"] == 2 and rows[1]["extraction"]["model"] == "Модель 2"
    older, matched = reader.sample(VacancyFilters(prompt_id=1), vacancy_id="102")
    assert matched == 1
    assert older[0]["extraction"]["id"] == 2 and older[0]["fields"]["nice_to_have"] == "Docker"
    assert reader.sample(VacancyFilters("Несуществующий запрос")) == ([], 0)
    with clickhouse.clickhouse_client() as client:
        assert client.query("SELECT getSetting('readonly')").first_row == (1,)


def answer(response):
    assert response.status_code in {200, 201}, response.text
    return response.json()


def test_bulk_participation_checks_revision_and_keeps_snapshots(db, tmp_path, monkeypatch):
    services = build_services(db, tmp_path)
    rows = [sample_row("1", {"key_skills": "PostgreSQL"}),
            sample_row("2", {"key_skills": "Kafka"}),
            sample_row("3", {"key_skills": "Docker"})]
    monkeypatch.setattr(services.demand.vacancies, "sample", lambda _: (rows, len(rows)))
    api = create_app(services, readiness=lambda: None, storage_status=lambda: {})
    with TestClient(api) as client:
        base = "/api/demand/workspaces"
        original = answer(client.post(base + "/sample", json={"min_df": 1}))
        path = f"{base}/{original['workspace_id']}"
        revision = original["revision"]
        snapshot = answer(client.post(path + "/snapshot", json={"revision": revision}))
        change = {"revision": revision, "vacancy_keys": ["2", "3"], "included": False}
        invalid = client.put(path + "/vacancies", json={**change, "vacancy_keys": ["2", "unknown"]})
        assert invalid.status_code == 404
        assert answer(client.get(path))["body"] == original["body"]
        assert answer(client.get(path))["revision"] == revision

        updated = answer(client.put(path + "/vacancies", json=change))
        assert updated["revision"] == revision + 1
        assert updated["body"]["excluded_vacancies"] == ["2", "3"]
        assert updated["body"]["included_count"] == 1
        assert {term["term"] for term in updated["body"]["terms"]} == {"postgresql"}

        assert client.put(path + "/vacancies", json={**change, "included": True}).status_code == 409
        assert answer(client.get(path))["revision"] == updated["revision"]
        restored = answer(client.put(path + "/vacancies", json={
            **change, "included": True, "revision": updated["revision"],
        }))
        assert restored["revision"] == revision + 2
        assert restored["body"]["excluded_vacancies"] == []
        assert restored["body"]["terms"] == original["body"]["terms"]
        assert answer(client.get(f"/api/demand/snapshots/{snapshot['snapshot_id']}")) == snapshot


def test_saved_selection_snapshot_and_operation_do_not_reread_source(db, tmp_path, contracts, monkeypatch):
    services = build_services(db, tmp_path)
    calls = []
    rows = [sample_row("1", {"key_skills": "Go", "requirements": "PostgreSQL"}),
            sample_row("2", {"key_skills": "Go, Kafka", "requirements": "Другие требования"})]

    def sample(filters, *, vacancy_id=None):
        calls.append((filters, vacancy_id))
        result = [row for row in rows if not vacancy_id or row["vacancy_id"] == vacancy_id]
        return result, len(result)

    monkeypatch.setattr(services.demand.vacancies, "sample", sample)
    definition, document = contracts[0]
    api = create_app(services, readiness=lambda: None, storage_status=lambda: {})
    with TestClient(api) as client:
        base = "/api/demand/workspaces"
        point = answer(client.post(base + "/sample", json={"source": "id", "value": "1"}))
        assert point["body"]["vacancies"][0]["quality"] == "partial"
        text = answer(client.post(base + "/sample", json={"source": "text", "value": "Текст требования PostgreSQL"}))
        assert text["body"]["vacancies"][0]["quality"] == "unstructured"
        assert text["body"]["terms"] and all(origin["field"] == "description" and origin["priority"] == 3
                                            for term in text["body"]["terms"] for origin in term["origins"])
        assert len(calls) == 1

        query = {"search_query": "Go разработчик", "experience": ["between3And6"], "min_df": 1}
        first = answer(client.post(base + "/sample", json=query))
        path = base + "/" + first["workspace_id"]
        second = answer(client.put(path + "/term", json={"revision": first["revision"], "term": "go", "selected": False}))
        stale = client.put(path + "/vacancy", json={"revision": first["revision"], "vacancy_key": "2", "included": False})
        assert stale.status_code == 409
        third = answer(client.put(path + "/vacancy", json={"revision": second["revision"], "vacancy_key": "2", "included": False}))
        assert answer(client.get(path))["body"] == third["body"]
        assert third["body"]["included_count"] == 1
        assert {row["term"] for row in third["body"]["terms"]} == {"go", "postgresql"}
        assert next(item for item in third["body"]["terms"] if item["term"] == "go")["selected"] is False
        assert len(calls) == 2
        snapshot = answer(client.post(path + "/snapshot", json={"revision": third["revision"]}))
        assert answer(client.post(path + "/snapshot", json={"revision": third["revision"]})) == snapshot
        assert [row["key"] for row in snapshot["body"]["vacancies"]] == ["1"]
        assert snapshot["body"]["selected_terms"] == ["postgresql"]

        rows[0] = sample_row("1", {"key_skills": "Go", "requirements": "Изменённые требования"})
        latest = answer(client.post(base + "/sample", json={**query, "workspace_id": first["workspace_id"],
                                                            "revision": third["revision"]}))
        assert next(item for item in latest["body"]["terms"] if item["term"] == "go")["selected"] is False
        assert snapshot == answer(client.get("/api/demand/snapshots/" + snapshot["snapshot_id"]))
        assert len(calls) == 3

        def forbidden(*args, **kwargs):
            pytest.fail("Подготовка операции обратилась к источнику вакансий")

        monkeypatch.setattr(services.demand.vacancies, "sample", forbidden)
        ids = [new_id(), new_id()]
        context = snapshot_body(definition, document)
        context.pop("demand")
        audit = {"actor": "оператор", "reason": "Проверка снимка спроса"}
        saved = answer(client.post("/api/runs/snapshots", json={
            **audit, "operation_id": ids[0], "snapshot_id": ids[1], "body": context,
            "demand_snapshot_id": snapshot["snapshot_id"],
        }))
        request = {**audit, "operation_id": ids[0], "snapshot_id": ids[1], "snapshot_hash": saved["checksum"],
                   "operation_type": context["operation_kind"], "request_id": new_id(),
                   "stages": [{"kind": "semantic_review", "title": "Проверка", "input": {}, "review": "report"}]}
        operation = answer(client.post("/api/operations", json=request))
        assert answer(client.post("/api/operations", json=request)) == operation
        run = answer(client.get("/api/runs/snapshots/" + ids[1]))["snapshot"]
        assert run["body"]["demand"] == {**snapshot["body"], "snapshot_id": snapshot["snapshot_id"],
                                          "checksum": snapshot["checksum"]}

    with pytest.raises(DatabaseError, match="immutable"):
        with db.connection() as conn:
            conn.execute("UPDATE demand_snapshots SET body = '{}' WHERE snapshot_id = %s", (snapshot["snapshot_id"],))
