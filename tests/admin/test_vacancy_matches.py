"""Подписки Go и Node.js, границы оценки и переход к письму."""

from base64 import urlsafe_b64encode
from datetime import datetime, timedelta, timezone
import json
from uuid import uuid4

from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import ec
from fastapi.testclient import TestClient
from psycopg.types.json import Jsonb
import pytest

from foundary.common import ApplicationError
from foundary.demand.application.vacancy_matches import MatchWorker, parse_result
from foundary.demand.infrastructure.web_push import WebPush
from foundary.resumes.infrastructure.postgres import PostgresVersionReader
from foundary.runtime.api import create_app
from foundary.runtime.bootstrap import build_services


def read(response):
    assert response.is_success, response.text
    return response.json()


class TestPush:
    __test__ = False
    public_key = "fixture"

    def __init__(self):
        self.calls = []

    def send(self, device, hh_id=None):
        self.calls.append(hh_id)
        if hh_id == "202":
            raise ApplicationError("VACANCY_PUSH_FAILED", "Служба недоступна.", 502)


def key_pair():
    return ec.generate_private_key(ec.SECP256R1())


def subscription_keys():
    point = key_pair().public_key().public_bytes(serialization.Encoding.X962,
                                                  serialization.PublicFormat.UncompressedPoint)
    return {"p256dh": urlsafe_b64encode(point).decode().rstrip("="),
            "auth": urlsafe_b64encode(b"a" * 16).decode().rstrip("=")}


def collect(db, services, rows, *, change="new"):
    run = services.collection.enqueue(settings={"query": "Backend"})
    run_id = run["run_id"]
    with db.connection(write=True) as conn:
        for hh_id, skill in rows:
            conn.execute("INSERT INTO vacancy_collection_keys VALUES (%s,%s) ON CONFLICT DO NOTHING",
                         (hh_id, int(hh_id)))
            card = {
                "title": "Backend " + skill, "description": "Требуется " + skill, "key_skills": skill,
                "url": "https://hh.ru/vacancy/" + hh_id, "employer": "Команда", "experience": "between3And6",
                "published_at": (datetime.now(timezone.utc) - timedelta(hours=1)).isoformat(),
                "archived": False,
            }
            conn.execute("INSERT INTO vacancy_collection_cards VALUES (%s,%s,%s,%s,true)",
                         (run_id, hh_id, Jsonb(card), change))
    services.collection.phase(run_id, "collection", "succeeded")
    services.collection.finish(run_id)
    return run_id


def test_match_worker_feed_budget_and_letter(db, tmp_path, contracts, monkeypatch):
    services = build_services(db, tmp_path)
    push = TestPush()
    monkeypatch.setattr(services.vacancy_push, "public_key", push.public_key)
    monkeypatch.setattr(services.vacancy_push, "send", push.send)
    app = create_app(services, readiness=lambda: None, storage_status=lambda: {})
    client = TestClient(app)
    audit = {"actor": "operator", "reason": "Проверка подписок"}
    versions = {}
    for skill, (definition, document) in zip(("Go", "Node.js"), contracts[:2], strict=True):
        read(client.post("/api/settings/revisions", json={
            "definition_id": definition["definition_id"], "revision_id": definition["revision_id"],
            "kind": "structure", "body": definition, **audit,
        }))
        next(item for item in document["entities"] if item["type"] == "skill")["values"]["value"] = "Опыт " + skill
        read(client.post("/api/versions", json={"document": document, **audit}))
        versions[skill] = document["version_id"]
    executor = read(client.post("/api/connections", json={
        "name": "Оценка", "adapter_type": "openai_compatible_chat",
        "model": "fixture", "endpoint": "https://example.org/v1/chat/completions",
    }))
    letter = read(client.post("/api/connections", json={
        "name": "Письмо", "adapter_type": "codex_host_runner", "model": "fixture",
    }))
    services.runner_writer.pulse(str(uuid4()), "ready", ("fixture",))
    subscriptions = {}
    subscription_fields = ("version_id", "selection_id", "connection_id", "name", "goal",
                           "required_terms", "enabled", "revision")
    for skill, version_id in versions.items():
        selection = read(client.post("/api/demand/selections", json={"name": skill, "search_query": skill}))
        subscriptions[skill] = read(client.post("/api/vacancy-match-subscriptions", json={
            "version_id": version_id, "selection_id": selection["selection_id"], "goal": skill,
            "name": skill, "connection_id": executor["connection_id"], "required_terms": [skill],
        }))
    go = subscriptions["Go"]
    go_path = "/api/vacancy-match-subscriptions/" + go["id"]
    available = read(client.get("/api/vacancy-match-subscriptions", params={"selection_id": go["selection_id"]}))
    assert available["subscriptions"] == [go] and "active_since" in go
    body = {key: go[key] for key in subscription_fields}
    paused = read(client.put(go_path, json={**body, "enabled": False}))
    assert not paused["enabled"]
    assert client.put(go_path, json=body).json()["code"] == "VACANCY_SUBSCRIPTION_CONFLICT"
    resumed = read(client.put(go_path, json={**body, "revision": paused["revision"]}))
    assert resumed["enabled"]
    options = read(client.get("/api/resume-workspace/versions"))["items"]
    assert {option["version_id"] for option in options} == set(versions.values())
    assert all(option["title"] and option["direction"] and option["kind"] == "source" for option in options)
    device = read(client.post("/api/vacancy-push/devices", json={
        "endpoint": "https://fcm.googleapis.com/send/fixture", "keys": subscription_keys(),
    }))
    assert read(client.post("/api/vacancy-push/devices/" + device["id"] + "/test"))["accepted"]

    examined = []

    def evaluate(connection, instructions, prompt):
        value = json.loads(prompt)
        skill = value["goal"]
        assert len(prompt) < 15_000 and connection["parameters"]["max_tokens"] == 1200
        assert skill in value["resume"] and skill in value["vacancy"]
        examined.append(skill)
        score = 65 if "Kubernetes" in value["vacancy"] else (91 if skill == "Go" else 83)
        return json.dumps({"score": score, "reason": "Проверка требований",
                           "matches": [{"resume": "Опыт " + skill, "vacancy": skill}],
                           "gaps": ["Kubernetes"] if score < 75 else []})

    worker = MatchWorker(services.vacancy_matches, PostgresVersionReader(db).get, services.demand.selection,
                         services.collection_connection, evaluate, push)
    rows = [("101", "Go Node.js"), ("202", "Node.js"), ("203", "Node.js Kubernetes"), ("204", "Python")]
    rows.extend((str(index), "Go") for index in range(301, 312))
    run_id = collect(db, services, rows)
    for _ in range(40):
        if not worker.run_one():
            break
    else:
        pytest.fail("Очередь не остановилась после исчерпания бюджета.")
    assert examined.count("Go") == 10 and examined.count("Node.js") == 3
    feed = read(client.get("/api/vacancy-matches"))["matches"]
    assert "204" not in {row["hh_id"] for row in feed} and "203" not in {row["hh_id"] for row in feed}
    match = read(client.get("/api/vacancy-matches/101"))
    assert [item["version_id"] for item in match["versions"]] == [versions["Go"], versions["Node.js"]]
    assert push.calls.count("101") == 1 and push.calls.count("202") == 1
    assert read(client.get("/api/vacancy-matches/202"))["versions"]
    assert read(client.post("/api/vacancy-matches/202/skip"))["skipped"]
    assert "202" not in {row["hh_id"] for row in read(client.get("/api/vacancy-matches"))["matches"]}
    # При повторном завершении запуска очередь остаётся прежней.
    services.collection.finish(run_id)
    assert not worker.run_one()
    assert len(examined) == 13
    next_day = datetime.now(timezone.utc) + timedelta(days=1)
    in_flight = services.vacancy_matches.claim(next_day)
    assert in_flight["name"] == "Go"
    operation = read(client.post("/api/versions/" + versions["Go"] + "/employer/cover-letter", json={
        "request_id": str(uuid4()), "connection_id": letter["connection_id"], "vacancy": match["card"],
    }))
    assert operation["operation_id"]

    conflict = client.delete(go_path, params={"revision": paused["revision"]})
    assert conflict.status_code == 409 and conflict.json()["code"] == "VACANCY_SUBSCRIPTION_CONFLICT"
    assert read(client.delete(go_path, params={"revision": resumed["revision"]})) == {"deleted": True}
    missing = client.delete(go_path, params={"revision": resumed["revision"]})
    assert missing.status_code == 404 and missing.json()["code"] == "VACANCY_SUBSCRIPTION_NOT_FOUND"
    assert client.put(go_path, json={**body, "revision": resumed["revision"] + 1}).status_code == 404
    assert read(client.get("/api/vacancy-match-subscriptions", params={"selection_id": go["selection_id"]})) == {
        "subscriptions": [],
    }
    pending_run = collect(db, services, [("901", "Go")])
    services.vacancy_matches.plan(pending_run, [
        (go["id"], resumed["revision"], "901", "removed-subscription", 1, None, {}),
    ])
    with db.connection() as conn:
        assert not conn.execute("SELECT 1 FROM vacancy_match_jobs WHERE run_id=%s", (pending_run,)).fetchone()
    services.vacancy_matches.finish(in_flight, {"score": 100})
    assert not services.vacancy_matches.claim(next_day)
    assert client.get("/api/vacancy-matches/" + in_flight["hh_id"]).status_code == 404

    node = subscriptions["Node.js"]
    node_path = "/api/vacancy-match-subscriptions/" + node["id"]
    node_paused = read(client.put(node_path, json={**{key: node[key] for key in subscription_fields}, "enabled": False}))
    assert read(client.delete(node_path, params={"revision": node_paused["revision"]})) == {"deleted": True}
    assert not read(client.get("/api/vacancy-match-subscriptions"))["subscriptions"]
    assert read(client.get("/api/vacancy-matches/101"))["versions"] == match["versions"]
    with db.connection() as conn:
        assert conn.execute("SELECT 1 FROM vacancy_push_deliveries WHERE hh_id='202' AND NOT done").fetchone()


def test_invalid_evidence_and_push_transport(tmp_path, monkeypatch):
    raised = {"score": 90, "reason": "Пример", "matches": [{"resume": "Чужая цитата", "vacancy": "Go"}], "gaps": []}
    with pytest.raises(ApplicationError, match="проверяемых"):
        parse_result(json.dumps(raised), {"resume": "Опыт Go", "vacancy": "Go"})
    pytest.importorskip("pywebpush")
    from requests import Response, Session

    responses = [201, 410]
    calls = []

    def request(self, method, url, **kwargs):
        calls.append((method, url, kwargs))
        response = Response()
        response.status_code = responses.pop(0)
        response._content = b""
        return response

    monkeypatch.setattr(Session, "request", request)
    path = tmp_path / "vapid.pem"
    path.write_bytes(key_pair().private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                                             serialization.NoEncryption()))
    push = WebPush(str(path), "mailto:operator@example.org")
    device = {"endpoint": "https://fcm.googleapis.com/send/fixture", "keys": subscription_keys()}
    assert push.public_key
    push.send(device, "101")
    assert calls[0][2]["allow_redirects"] is False
    assert calls[0][2]["headers"]["content-encoding"] == "aes128gcm"
    assert "Найдена".encode() not in calls[0][2]["data"]
    with pytest.raises(ApplicationError) as expired:
        push.send(device)
    assert expired.value.code == "VACANCY_PUSH_EXPIRED"
