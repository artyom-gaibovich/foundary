"""Сквозные сценарии разработки профессионального направления."""

from copy import deepcopy
import json

from fastapi.testclient import TestClient
import pytest

from foundary.common import canonical, new_id
from foundary.runs.application.model_context import model_prompt, model_result
from foundary.runs.infrastructure.model_provider import OpenAIChatProvider
from foundary.runtime.api import create_app
from foundary.runtime.bootstrap import build_provider_worker, build_services
from foundary.settings.domain.design_proposal import check_design

from test_model_connections import TOKEN, TestRunnerTransport, save
from test_settings import profession, rule

ROOT = "/api/profession-design/sessions"
AUDIT = {"actor": "local_operator", "reason": "Проверено в интервью"}


def client_for(db, files, runner_token=None):
    return TestClient(create_app(build_services(db, files), readiness=lambda: None, storage_status=lambda: {},
                                 runner_token_file=runner_token))


def test_interview_session_does_not_require_resume(db, tmp_path):
    client = client_for(db, tmp_path)
    assert client.get("/api/versions").json() == {"versions": []}
    base = "/api/profession-design/sessions"
    created = client.post(base, json={"title": "Преподаватель"})
    assert created.status_code == 201, created.text
    session = created.json()
    assert session["workspace"] is None
    path = f"{base}/{session['session_id']}"
    body = {"message_id": new_id(), "text": "Нужно направление для преподавателя."}
    for _ in range(2):
        response = client.post(path + "/messages", json=body)
        assert response.status_code == 201, response.text
    assert client.post(path + "/messages", json={**body, "text": "Иной ввод."}).status_code == 409
    restored = client_for(db, tmp_path).get(path).json()
    assert [message["text"] for message in restored["messages"]] == [body["text"]]
    assert restored["definition_id"] == session["definition_id"]
    assert client.get(base).json()["sessions"][0]["session_id"] == session["session_id"]


def payload(message, body=None, revision=None):
    changes = {**body, "definition": body["structure"]} if body else None
    if changes:
        del changes["structure"]
    return {"message": message, "proposal": {"expected_revision_id": revision, "changes": changes} if changes else None}


def started(client, title):
    created = client.post(ROOT, json={"title": title})
    assert created.is_success, created.text
    return f"{ROOT}/{created.json()['session_id']}"


def send(client, path, text, connection, revision=None, version=None):
    message_id = new_id()
    saved = client.post(path + "/messages", json={"message_id": message_id, "text": text})
    assert saved.is_success, saved.text
    response = client.post(f"{path}/messages/{message_id}/run", json={
        "connection_id": connection["connection_id"], "expected_revision_id": revision, "source_version_id": version,
    })
    return message_id, response


def decide(client, operation_id, action="accept", *, selection=None):
    endpoint = f"/api/operations/{operation_id}"
    task = client.get(endpoint).json()
    default = {"profession_design": True, "semantic_reviews": []}
    return client.post(endpoint + "/decisions", json={**task["decision_target"], **AUDIT, "action": action,
                                                       "decision_id": new_id(), "selection": default if selection is None else selection})


def approve(client, path, revision):
    return client.post(path + "/approve", json={"expected_revision_id": revision, "reason": AUDIT["reason"]})


@pytest.fixture
def interview(db, tmp_path, monkeypatch):
    master = tmp_path / "master.key"
    master.write_bytes(b"m" * 32)
    master.chmod(0o600)
    token = tmp_path / "runner.token"
    token.write_text(TOKEN)
    token.chmod(0o600)
    monkeypatch.setenv("FOUNDARY_MASTER_KEY_FILE", str(master))
    client = client_for(db, tmp_path, token)
    queued = []
    prompts = []

    def respond(self, connection, instructions, prompt, deadline):
        if prompt == "Ответь одним словом OK.":
            return "OK"
        prompts.append((instructions, json.loads(prompt)))
        return canonical(queued.pop(0))

    monkeypatch.setattr(OpenAIChatProvider, "_request", respond)
    provider = save(client, "Модели", "synthetic", "http://127.0.0.1:19001/v1/chat/completions")
    worker = build_provider_worker(db, "interview-test")
    return client, provider, worker, queued, prompts, token


@pytest.mark.parametrize("example,title", [(0, "Разработка ПО"), (1, "Преподаватель")])
def test_two_trial_interviews_and_immutable_approval(db, tmp_path, contracts, interview, example, title):
    client, provider, worker, replies, prompts, token = interview
    path = started(client, title)
    question_id, response = send(client, path, "Начнём разработку направления.", provider)
    assert response.is_success, response.text
    replies.append(payload("Какой результат работы нужно показать?"))
    assert worker.run_one()
    assert client.get(path).json()["messages"][0]["answer"] == "Какой результат работы нужно показать?"
    assert prompts[-1][1]["input"]["conversation"] == [{"role": "operator", "text": "Начнём разработку направления."}]
    assert decide(client, question_id).is_success

    body = profession(*contracts[example])
    body["rules"].append(rule("SCOPE-001", scope={"profession": [body["structure"]["profession_key"]]}))
    operation_id, response = send(client, path, "Сохраните понятный состав работы и проверяемый результат.", provider)
    assert response.is_success, response.text
    replies.append(payload("Подготовлена структура с проверяемым примером.", body))
    assert worker.run_one()
    assert len(prompts[-1][1]["input"]["conversation"]) == 3
    assert prompts[-1][1]["source_document"] is None
    assert "Проверка и утверждение" in prompts[-1][1]["input"]["methodology"]
    assert prompts[-1][1]["schema"]["required"] == ["message", "proposal"]

    restarted = client_for(db, tmp_path, token)
    session = restarted.get(path).json()
    assert session["workspace"] is None
    assert session["messages"][-1]["status"] == "waiting_decision"
    checked = restarted.post(path + "/check", json={"operation_id": operation_id})
    assert checked.is_success, checked.text
    report = checked.json()
    assert report["before"] is None and report["can_apply"]
    assert report["examples_checked"] == 1 and report["methods"] == [{"rule_id": "SCOPE-001", "method": "human"}]
    assert decide(restarted, operation_id, selection={}).json()["code"] == "DECISION_INVALID"
    assert decide(restarted, operation_id).is_success
    draft = restarted.get(path).json()["workspace"]
    assert draft["latest"]["stage"] == "draft"
    assert draft["active"] is None

    first = approve(restarted, path, draft["latest"]["revision_id"])
    assert first.status_code == 201, first.text
    active = first.json()["active"]
    second_body = deepcopy(active["body"])
    second_body["structure"]["label"] += " v2"
    op, response = send(restarted, path, "Уточним название.", provider, active["revision_id"])
    assert response.is_success, response.text
    replies.append(payload("Предлагаю уточнение.", second_body, active["revision_id"]))
    assert worker.run_one() and decide(restarted, op).is_success
    second_draft = restarted.get(path).json()["workspace"]["latest"]
    second = approve(restarted, path, second_draft["revision_id"]).json()["active"]
    assert second["body"]["structure"]["label"].endswith(" v2")
    recovery = restarted.post(path + "/approve", json={
        "reason": AUDIT["reason"], "expected_revision_id": second["revision_id"], "restored_from": active["revision_id"],
    })
    assert recovery.status_code == 201, recovery.text
    restored = recovery.json()
    assert restored["active"]["revision_id"] not in (first.json()["active"]["revision_id"], second["revision_id"])
    assert restored["active"]["body"]["structure"]["label"] == active["body"]["structure"]["label"]
    assert restarted.get("/api/versions").json() == {"versions": []}


def test_stale_invalid_and_rejected_proposals_preserve_settings(contracts, interview):
    client, provider, worker, replies, _, _ = interview
    path = started(client, "Преподаватель")
    body = profession(*contracts[1])
    session = client.get(path).json()
    settings = f"/api/settings/workspaces/{session['definition_id']}"
    invalid = deepcopy(body)
    invalid["structure"]["executable"] = "print(1)"
    op, response = send(client, path, "Проверить структуру.", provider)
    assert response.is_success
    replies.append(payload("Предложение к проверке.", invalid))
    assert worker.run_one()
    rejected = client.post(path + "/check", json={"operation_id": op})
    assert rejected.status_code == 422
    assert rejected.json()["details"] == [{"path": "body.structure", "reason": "additionalProperties"}]
    assert decide(client, op).status_code == 422
    assert client.get(path).json()["workspace"] is None
    assert decide(client, op, "reject").is_success

    body["rules"] = [rule("FIRST", conflicts_with=["SECOND"], scope={"grade": ["senior"]}), rule("SECOND")]
    op, response = send(client, path, "Проверить правила.", provider)
    assert response.is_success
    replies.append(payload("Предложение к проверке.", body))
    assert worker.run_one()
    report = client.post(path + "/check", json={"operation_id": op}).json()
    assert not report["can_apply"]
    assert "RULE_CONFLICT" in [item["code"] for item in report["findings"]]
    assert decide(client, op).json()["code"] == "DESIGN_CHECK_FAILED"
    assert decide(client, op, "reject").is_success

    body["rules"] = []
    op, response = send(client, path, "Проверить редакцию.", provider)
    assert response.is_success
    replies.append(payload("Я вижу исходный черновик.", body))
    assert worker.run_one()
    saved = client.put(settings, json={**AUDIT, "kind": "profession", "stage": "draft",
                                       "expected_revision_id": None, "body": body})
    assert saved.status_code == 201, saved.text
    conflict = decide(client, op)
    assert conflict.status_code == 409 and conflict.json()["code"] == "REVISION_CONFLICT"
    assert client.post(path + "/check", json={"operation_id": op}).status_code == 409
    assert client.get(path).json()["workspace"] == saved.json()


def test_it_achievement_with_missing_evidence_is_rejected(contracts, interview):
    client, provider, worker, replies, _, _ = interview
    path = started(client, "Разработка ПО")
    body = profession(*contracts[0])
    example = body["examples"][0]
    achievement = next(entity for entity in example["document"]["entities"] if entity["type"] == "achievement")
    achievement["values"]["text"] = "Сделал систему быстрее."
    operation_id, response = send(client, path, "Проверить формулировку достижения.", provider)
    assert response.is_success
    replies.append(payload("Проверьте формулировку.", body))
    assert worker.run_one()
    response = client.post(path + "/check", json={"operation_id": operation_id})
    assert response.status_code == 422
    assert response.json()["details"][0]["path"].endswith(".values.text.what")
    assert decide(client, operation_id).status_code == 422
    assert client.get(path).json()["workspace"] is None


def test_proposal_that_extends_an_override_outside_its_scope_is_blocked(contracts):
    body = profession(*contracts[1])
    base = rule("TONE", scope={"grade": ["mid"]})
    proposal = rule("TONE", scope={"grade": ["mid", "senior"]}, overrides_revision_id=base["revision_id"])
    body["rules"] = [proposal]
    pack = {"kind": "rule_pack", "revision_id": new_id(), "body": {
        "label": "Базовые правила", "placement": "general", "rules": [base],
    }}
    report = check_design(body, new_id(), [pack])
    assert not report["can_apply"]
    assert report["findings"][0]["reason"] == "Исходная редакция не действует во всей области переопределения."


def test_provider_and_codex_share_draft_contract_and_retry_cancel(contracts, interview):
    client, provider, worker, replies, prompts, _ = interview
    codex = save(client, "Рабочий Codex", "test-codex")
    path = started(client, "Преподаватель")
    _, response = send(client, path, "Проверить соединение.", codex)
    assert response.json()["code"] == "RUNNER_OFFLINE"
    assert client.get(path).json()["messages"][-1]["operation_id"] is None
    worker_id = new_id()
    runner = TestRunnerTransport(client, worker_id)
    runner.request("PUT", "/presence", {"state": "ready", "models": ["test-codex"]})
    op, response = send(client, path, "Собрать первый черновик.", provider)
    assert response.is_success
    replies.append(payload("Готов черновик.", profession(*contracts[1])))
    assert worker.run_one() and decide(client, op).is_success

    revision = client.get(path).json()["workspace"]["latest"]["revision_id"]
    failed, response = send(client, path, "Уточнить проверку.", provider, revision)
    assert response.is_success
    replies.append({"unexpected": True})
    assert worker.run_one()
    error = client.get(path).json()["messages"][-1]
    assert error["status"] == "failed" and error["error_code"] == "EXECUTOR_RESPONSE_INVALID"
    assert client.post(f"/api/operations/{failed}/retry", json=AUDIT).is_success
    replies.append(payload("Какая проверка важнее?"))
    assert worker.run_one()
    assert decide(client, failed, "reject").is_success
    provider_context = prompts[-1][1]

    op, response = send(client, path, "Уточнить проверку другим исполнителем.", codex, revision)
    assert response.is_success, response.text
    lease = runner.claim(worker_id, ("profession_proposal",))
    assert lease.authority.operation_id == op
    codex_context = json.loads(model_prompt(lease))
    for key in ("draft", "methodology", "expected_revision_id", "check_methods", "detectors", "rule_layers"):
        assert codex_context["input"][key] == provider_context["input"][key]
    assert codex_context["definition"] == provider_context["definition"]
    assert codex_context["schema"] == provider_context["schema"]
    runner.start(lease.authority)
    result = model_result(lease, canonical(payload("Уточните критерий.")))
    assert client.post(f"/api/operations/{op}/cancel", json=AUDIT).is_success
    with pytest.raises(Exception) as late:
        runner.complete(lease.authority, result)
    assert late.value.code == "OPERATION_CANCELLED"
    runner.acknowledge_cancel(lease.authority)
    assert client.get(path).json()["messages"][-1]["status"] == "cancelled"

    op, response = send(client, path, "Уточнить словарь через Codex.", codex, revision)
    assert response.is_success, response.text
    lease = runner.claim(worker_id, ("profession_proposal",))
    runner.start(lease.authority)
    generated = {"message": "Дополнен словарь направления.", "proposal": {
        "expected_revision_id": revision, "changes": {"dictionary": [{"term": "Модуль", "aliases": ["Учебный блок"]}]},
    }}
    runner.complete(lease.authority, model_result(lease, canonical(generated)))
    assert client.get(path).json()["messages"][-1]["proposal"] == generated["proposal"]
    assert decide(client, op).is_success
    assert client.get(path).json()["workspace"]["latest"]["body"]["dictionary"] == generated["proposal"]["changes"]["dictionary"]
