"""Сохранённые настройки отбора, предел и независимые расчёты."""

from fastapi.testclient import TestClient

from foundary.demand.domain.workspace import MAX_SAMPLE, vacancy_record
from foundary.runtime.api import create_app
from foundary.runtime.bootstrap import build_services


def vacancy(key, skills):
    return vacancy_record("clickhouse", key, key, skills, None, None, {"key_skills": skills})


def response_json(response):
    assert response.is_success, response.text
    return response.json()


def test_independent_selections_keep_decisions_and_old_snapshots(db, tmp_path, monkeypatch):
    services = build_services(db, tmp_path)
    app = create_app(services, readiness=lambda: None, storage_status=lambda: {})
    rows = {"Go": [vacancy("1", "Go"), vacancy("2", "Docker"), vacancy("3", "Kafka")],
            "Node.js": [vacancy("4", "Node.js")]}
    searches = []

    def sample(filters):
        searches.append(filters)
        found = rows[filters.search_query]
        return found[:filters.limit], len(found)

    monkeypatch.setattr(services.demand.vacancies, "sample", sample)
    base = "/api/demand"
    with TestClient(app) as client:
        go_body = {"name": "Backend Go", "search_query": "Go", "prompt_id": 1, "limit": None,
                   "collection_query": "Исторический запрос", "unknown_publication": "only", "min_df": 1}
        node_body = {"name": "Backend Node.js", "search_query": "Node.js", "prompt_id": 2,
                     "publication_days": 60, "sources": ["key_skills"], "min_df": 1}
        go = response_json(client.post(base + "/selections", json=go_body))
        node = response_json(client.post(base + "/selections", json=node_body))
        assert client.post(base + "/selections", json={**go_body, "name": "backend go"}).status_code == 409
        assert searches == []
        go_path, node_path = (base + "/selections/" + item["selection_id"] for item in [go, node])
        go_workspace, node_workspace = (base + "/workspaces/" + item["selection_id"] for item in [go, node])
        assert [item["name"] for item in response_json(client.get(base + "/selections"))["selections"]] == [
            "Backend Go", "Backend Node.js",
        ]
        assert client.get(go_workspace).status_code == 404
        first_input = {"selection_revision": 1, "workspace_revision": 0}
        original = response_json(client.post(go_path + "/sample", json=first_input))
        node_calculation = response_json(client.post(node_path + "/sample", json=first_input))
        assert searches[0].limit is None and searches[0].unknown_publication == "only"
        assert searches[1].publication_days == 60 and searches[1].prompt_id == 2
        assert original["body"]["included_count"] == 3 and node_calculation["body"]["included_count"] == 1
        assert original["body"]["selection"]["revision"] == 1
        revised = response_json(client.put(go_workspace + "/vacancies", json={
            "revision": original["revision"], "vacancy_keys": ["2", "3"], "included": False,
        }))
        snapshot = response_json(client.post(go_workspace + "/snapshot", json={"revision": revised["revision"]}))
        update = {**go_body, "revision": 1, "limit": 3, "publication_days": 90, "unknown_publication": "include"}
        renamed = response_json(client.put(go_path, json=update))
        assert renamed["revision"] == 2
        assert client.put(go_path, json=update).status_code == 409
        assert client.post(go_path + "/sample", json=first_input).status_code == 409
        assert response_json(client.get(go_workspace))["revision"] == revised["revision"]
        assert len(searches) == 2

        rows["Go"] = [vacancy("1", "Go"), vacancy("2", "Docker"), vacancy("5", "PostgreSQL")]
        recalculated = response_json(client.post(go_path + "/sample", json={
            "selection_revision": 2, "workspace_revision": revised["revision"],
        }))
        assert recalculated["body"]["excluded_vacancies"] == ["2"]
        assert recalculated["body"]["selection"]["revision"] == 2
        assert recalculated["body"]["included_count"] == 2
        assert revised["body"]["input"]["filters"]["limit"] is None
        assert response_json(client.get(node_workspace)) == node_calculation
        assert response_json(client.get(base + "/snapshots/" + snapshot["snapshot_id"])) == snapshot
        [retained] = response_json(client.get(go_workspace + "/snapshots"))["snapshots"]
        assert retained["snapshot_id"] == snapshot["snapshot_id"]
        options = response_json(client.get("/api/adaptations/inputs", params={"demand_id": snapshot["snapshot_id"]}))
        assert options["demand"][0]["snapshot_id"] == snapshot["snapshot_id"]
        assert options["demand"][0]["label"] == "Backend Go"


def test_over_limit_keeps_previous_workspace(db, tmp_path, monkeypatch):
    services = build_services(db, tmp_path)
    app = create_app(services, readiness=lambda: None, storage_status=lambda: {})
    monkeypatch.setattr(services.demand.vacancies, "sample", lambda filters: ([vacancy("1", "Go")], MAX_SAMPLE + 12))
    with TestClient(app) as client:
        base = "/api/demand/workspaces"
        original = response_json(client.post(base + "/sample", json={"limit": 1}))
        result = client.post(base + "/sample", json={
            "limit": None, "workspace_id": original["workspace_id"], "revision": original["revision"],
        })
        assert result.status_code == 422 and result.json()["code"] == "DEMAND_SAMPLE_TOO_LARGE"
        assert str(MAX_SAMPLE + 12) in result.json()["message"]
        assert response_json(client.get(base + "/" + original["workspace_id"])) == original
