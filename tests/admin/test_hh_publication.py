"""План и отправка через локальное API с управляемой подменой hh."""

from contextlib import contextmanager
from types import SimpleNamespace

from fastapi.testclient import TestClient
import pytest

from foundary.common import ApplicationError, new_id
from foundary.employer.infrastructure.hh import BrowserPublication, HhBrowser
from foundary.runtime.api import create_app
from foundary.runtime.bootstrap import build_services

TARGET = "0123456789abcdef0123456789abcdef01234567"
AUDIT = {"actor": "local_operator", "reason": "Проверка плана hh"}
SECRET = "synthetic-hh-session-secret"


class BrowserDouble:
    def __init__(self):
        self.online = False
        self.fail_after_send = False
        self.calls = []

    def readiness(self):
        return {"ready": self.online, "code": "READY" if self.online else "HH_LOGIN_REQUIRED"}

    @contextmanager
    def authorize(self, target):
        if not self.online:
            raise ApplicationError("HH_LOGIN_REQUIRED", "Войдите в hh.", 409)
        assert target == TARGET
        yield self

    def publish(self, plan):
        self.calls.append(plan)
        if self.fail_after_send:
            raise TimeoutError(SECRET)
        return {"status": "succeeded", "code": "HH_CONFIRMED", "steps": []}


def ok(response):
    assert response.is_success, response.json()
    return response.json()


@pytest.fixture
def publisher(db, tmp_path, contracts):
    browser = BrowserDouble()
    services = build_services(db, tmp_path, hh_browser=browser)
    app = create_app(services, readiness=lambda: None, storage_status=lambda: {})
    client = TestClient(app)
    for definition, document in contracts:
        ok(client.post("/api/settings/revisions", json={
            "definition_id": definition["definition_id"], "revision_id": definition["revision_id"],
            "kind": "structure", "body": definition, **AUDIT,
        }))
        ok(client.post("/api/versions", json={"document": document, **AUDIT}))
    return client, browser, [document for _, document in contracts]


def prepare(client, doc, *, visibility="preserve", placement="about"):
    return ok(client.post(f"/api/versions/{doc['version_id']}/publications",
                          json={"target": TARGET, "visibility": visibility, "placement": placement}))


def action(client, plan, name, body=None):
    return client.post(f"/api/hh/publications/{plan['plan_id']}/{name}",
                       json={"fingerprint": plan["fingerprint"]} if body is None else body)


def confirm(client, plan):
    ok(action(client, plan, "confirm/content"))
    ok(action(client, plan, "confirm/visibility"))


def test_plan_lists_it_and_teaching_fields_without_calling_hh(publisher):
    client, browser, (it, teaching) = publisher
    assert ok(client.get("/api/hh/session"))["code"] == "HH_LOGIN_REQUIRED"
    for doc, section in ((it, "experience"), (teaching, "courses")):
        blocked = prepare(client, doc, placement="review")
        assert blocked["body"]["issues"]
        assert any(row["limitation"] for row in blocked["body"]["mapping"] if not row["destination"])
        assert action(client, blocked, "confirm/content").json()["code"] == "HH_PLAN_BLOCKED"
        plan = prepare(client, doc)
        assert not plan["body"]["issues"]
        assert all(row["destination"] for row in plan["body"]["mapping"])
        assert any(row.get("limitation") and row["destination"] == "О себе" for row in plan["body"]["mapping"])
        assert plan["body"]["fields"]["about"] and plan["body"]["fields"]["title"]
        assert any(row["entity_id"] in doc["sections"][section] and row["value"] in plan["body"]["fields"]["about"]
                   for row in plan["body"]["mapping"])
    assert not browser.calls


def test_separate_confirmations_and_latest_version_gate_the_external_call(publisher):
    client, browser, (doc, _) = publisher
    plan = prepare(client, doc)
    assert action(client, plan, "send").json()["code"] == "HH_CONFIRMATION_REQUIRED"
    ok(action(client, plan, "confirm/visibility"))
    assert action(client, plan, "send").json()["code"] == "HH_CONFIRMATION_REQUIRED"
    ok(action(client, plan, "confirm/content"))
    assert action(client, plan, "send").json()["code"] == "HH_LOGIN_REQUIRED"
    assert not browser.calls

    changed = prepare(client, doc, visibility="employers")
    confirm(client, changed)
    assert action(client, plan, "send").json()["code"] == "HH_PLAN_CLOSED"
    changed_fields = prepare(client, doc, visibility="employers", placement="review")
    assert changed_fields["body"]["fields"] != changed["body"]["fields"]
    assert action(client, changed, "send").json()["code"] == "HH_PLAN_CLOSED"
    changed = prepare(client, doc, visibility="employers")
    confirm(client, changed)
    new_doc = {**doc, "version_id": new_id()}
    ok(client.post("/api/versions", json={"document": new_doc, "parent_version_id": doc["version_id"], **AUDIT}))
    new_plan = prepare(client, new_doc, visibility="employers")
    assert new_plan["fingerprint"] != changed["fingerprint"]
    assert action(client, changed, "send").json()["code"] == "HH_PLAN_CLOSED"
    assert action(client, new_plan, "send").json()["code"] == "HH_CONFIRMATION_REQUIRED"
    assert action(client, new_plan, "send", {"fingerprint": plan["fingerprint"]}).json()["code"] == "HH_PLAN_STALE"
    assert not browser.calls
    confirm(client, new_plan)
    browser.online = True
    assert ok(action(client, new_plan, "send"))["status"] == "succeeded"
    assert browser.calls == [new_plan["body"]]
    assert action(client, new_plan, "send").status_code == 409


def test_timeout_requires_readback_and_blocks_other_plans_for_same_hh_resume(publisher, caplog):
    client, browser, (doc, _) = publisher
    plan = prepare(client, doc, visibility="employers")
    confirm(client, plan)
    browser.online = browser.fail_after_send = True
    uncertain = ok(action(client, plan, "send"))
    assert uncertain["status"] == "unknown"
    assert uncertain["result"]["code"] == "HH_RESPONSE_UNKNOWN"
    assert SECRET not in str(uncertain) + caplog.text
    assert action(client, plan, "send").status_code == 409
    successor = prepare(client, doc)
    confirm(client, successor)
    assert action(client, successor, "send").json()["code"] == "HH_RESULT_PENDING"
    assert len(browser.calls) == 1
    assert action(client, plan, "review", {"visibility": "employers"}).json()["code"] == "HH_REVIEW_INCOMPLETE"
    restored = ok(action(client, plan, "review", {"visibility": "employers", **plan["body"]["fields"]}))
    assert restored["status"] == "succeeded"
    assert restored["result"]["code"] == "HH_READBACK_MATCH"
    assert len(browser.calls) == 1
    assert ok(action(client, successor, "cancel", {}))["status"] == "cancelled"
    assert action(client, successor, "send").status_code == 409


def test_browser_write_uses_only_planned_fields_and_does_not_retry(caplog):
    class Request:
        def __init__(self):
            self.sent = []

        def post(self, _url, *, data, headers, **options):
            self.sent.append((data, options["max_retries"]))
            assert headers["x-xsrftoken"] == SECRET
            if len(self.sent) == 2:
                raise TimeoutError(f"internal call with {SECRET}")
            return SimpleNamespace(status=200, json=lambda: {
                "resume": {"_attributes": {"hash": TARGET, "percent": 95, "token": SECRET}},
            })

    request = Request()
    adapter = BrowserPublication(SimpleNamespace(request=request), SECRET)
    outcome = adapter.publish({"target": TARGET, "visibility": "employers", "fields": {"title": "Тест", "about": "Описание"}})
    assert request.sent == [({"title": ["Тест"]}, 0), ({"skills": ["Описание"]}, 0)]
    assert outcome["status"] == "unknown"
    assert outcome["steps"] == [{"field": "title", "status": "confirmed"}, {"field": "about", "status": "unknown"}]
    assert SECRET not in str(outcome) + caplog.text
    assert HhBrowser(None).readiness()["code"] == "HH_LOGIN_REQUIRED"
