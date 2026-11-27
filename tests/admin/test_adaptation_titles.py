"""Адаптация целевого заголовка и согласованные замены должностей в опыте."""

from copy import deepcopy
import json

import pytest

from test_resume_import import (
    accept_adaptation, adaptation_decision, import_flow, prepare_adaptation, prepared_structure, setup_adaptation,
)
from foundary.common import canonical
from foundary.resumes.domain.adaptation_generation import editable_fields
from foundary.runs.infrastructure.model_provider import OpenAIChatProvider
from foundary.runtime.bootstrap import build_services


@pytest.mark.parametrize(("policy", "alter_company"), [("honest", False), ("overreach", False), ("overreach", True)])
def test_adaptation_titles_follow_the_approved_policy(db, tmp_path, import_flow, contracts, policy, alter_company):
    client, _, worker, replies = import_flow
    definition, source = deepcopy(contracts[0])
    first_job = next(item for item in source["entities"] if item["type"] == "job")
    first_job["values"]["position"] = "Frontend-разработчик"
    second_project = next(item for item in source["entities"] if item["type"] == "project"
                          and item["id"] not in first_job["values"]["projects"])
    second_project["values"]["technologies"] = ["React"]
    draft, _, request = setup_adaptation(import_flow, (definition, source), policy)
    target = "Go-разработчик"
    prepared = prepare_adaptation(client, {**request, "role": target})
    plan = prepared["stages"][0]["input"]["plan"]
    document = plan["generation_document"]
    assert next(item for item in document["entities"] if item["type"] == "person")["values"]["role"] == target
    assert plan["headline"]["after"] == target and plan["summary_binding"] == "about.summary"
    job = next(item for item in draft["document"]["entities"] if item["type"] == "job")
    positions = {item["id"]: item["values"]["position"] for item in document["entities"] if item["type"] == "job"}
    assert positions[job["id"]] == (target if policy == "overreach" else "Frontend-разработчик")
    other_job = next(item for item in draft["document"]["entities"] if item["type"] == "job" and item["id"] != job["id"])
    assert positions[other_job["id"]] == other_job["values"]["position"]
    if policy == "overreach":
        [suggestion] = plan["job_titles"]
        assert (suggestion["entity_id"], suggestion["before"], suggestion["after"]) == (
            job["id"], "Frontend-разработчик", target,
        )
        assert all(ref["entity_id"] in job["values"]["projects"] and ref["source_refs"]
                   for ref in suggestion["evidence_refs"])
        assert suggestion["evidence_refs"]

    titles_path = f"/api/adaptations/{prepared['operation_id']}/job-titles"
    if policy == "honest":
        edited = client.post(titles_path, json={"expected_revision": prepared["revision"], "titles": {job["id"]: target}})
        assert edited.json()["code"] == "ADAPTATION_TITLE_POLICY"
    else:
        cleared = client.post(titles_path, json={"expected_revision": prepared["revision"], "titles": {}})
        assert cleared.status_code == 201, cleared.text
        assert cleared.json()["stages"][0]["input"]["plan"]["job_titles"] == []
        manual_title = "Разработчик Go-бэкенда"
        edited = client.post(titles_path, json={"expected_revision": prepared["revision"], "titles": {job["id"]: manual_title}})
        assert edited.status_code == 201, edited.text
        edited_plan = edited.json()["stages"][0]["input"]["plan"]
        assert edited_plan["job_titles"] == [
            {"entity_id": job["id"], "field": "position", "before": job["values"]["position"], "after": manual_title},
        ]

    operation_id = prepared["operation_id"]
    operation_path = f"/api/operations/{operation_id}"
    approved = client.post(operation_path + "/decisions", json=adaptation_decision(prepared, "approve"))
    assert approved.is_success, approved.text
    result = deepcopy(plan["generation_document"])
    result_job = next(item for item in result["entities"] if item["id"] == job["id"])
    assert result_job["values"]["position"] == (target if policy == "overreach" else job["values"]["position"])
    edits = [{"entity_id": job["id"], "field": "company", "value": "Другой работодатель",
              "reason": "Проверка защищённого поля."}] if alter_company else []
    replies.append({"edits": edits, "findings": [
        {"rule_id": "CR-006", "status": "pass", "message": "Сохранены подтверждённые сведения."},
    ]})
    assert worker.run_one()
    outcome = client.get(operation_path).json()
    if alter_company:
        assert outcome["status"] == "failed"
        assert outcome["attempts"][0]["error_code"] == "EXECUTOR_RESPONSE_INVALID"
        return

    report = accept_adaptation(client, outcome)["body"]
    changed_positions = [item for item in report["changes"] if item["field"] == "position"]
    assert len(changed_positions) == int(policy == "overreach")
    assert all(item["origin"] == "plan" for item in changed_positions)
    if changed_positions:
        assert changed_positions[0]["evidence_refs"] == plan["job_titles"][0]["evidence_refs"]
    assert build_services(db, tmp_path).deliver_acceptance_events.execute() == 1
    version_id = client.get(operation_path).json()["acceptance"]["version_id"]
    accepted = client.get(f"/api/versions/{version_id}").json()["body"]
    assert next(item for item in accepted["entities"] if item["id"] == job["id"]) == result_job


def test_adaptation_corrects_summary_before_saving_review(import_flow, contracts, monkeypatch):
    client, _, worker, _ = import_flow
    _, _, request = setup_adaptation(import_flow, contracts[0], "overreach")
    prepared = prepare_adaptation(client, {**request, "role": "Разработчик учебных сервисов", "profile": "monster"})
    operation_id = prepared["operation_id"]
    path = f"/api/operations/{operation_id}"
    assert client.post(path + "/decisions", json=adaptation_decision(prepared, "approve")).is_success
    plan = prepared["stages"][0]["input"]["plan"]
    original = plan["generation_document"]
    about = next(item for item in original["entities"] if item["type"] == "about")
    summary = "Разрабатываю учебные сервисы."
    corrections = []

    def answer(self, connection, instructions, prompt, timeout):
        context = json.loads(prompt)
        fields = context["input"]["editable_fields"]
        summary_field = next(item for item in fields if item["purpose"] == "summary")
        assert summary_field["entity_id"] == about["id"]
        assert "kafka" in summary_field["excluded_terms"]
        correction = context.get("correction")
        if correction:
            corrections.extend(correction["findings"])
        return canonical({
            "edits": [{"entity_id": about["id"], "field": "summary",
                       "value": summary if correction else summary + " Использую Kafka.",
                       "reason": "Акцент на опыте разработки учебных сервисов."}],
            "findings": [{"rule_id": "CR-006", "status": "pass", "message": "Исходный опыт сохранён."}],
        })

    monkeypatch.setattr(OpenAIChatProvider, "_request", answer)
    assert worker.run_one()
    operation = client.get(path).json()
    saved = operation["stages"][0]["result"]["payload"]["document"]
    expected = deepcopy(original)
    next(item for item in expected["entities"] if item["id"] == about["id"])["values"]["summary"] = summary
    assert saved == expected
    assert [(item["rule_id"], item["path"]) for item in corrections] == [("EV-003", "summary")]
    report = client.get(f"/api/adaptations/{operation_id}/review").json()["body"]
    assert report["status"] in {"pass", "weak"}


def test_adaptation_focuses_go_experience_before_rendering(import_flow, contracts):
    client, _, worker, replies = import_flow
    definition, source = deepcopy(contracts[0])
    entities = {item["id"]: item for item in source["entities"]}
    project = next(item for item in entities.values() if item["type"] == "project")
    project["values"]["description"] = "Сервис на Go с операторской панелью на React."
    project["values"]["technologies"] += ["React", "Next.js", "WebSocket"]
    frontend, backend = project["values"]["achievements"]
    frontend_text = "Устранил 2 ошибки в навигации портала на Next.js и React с помощью адаптивной вёрстки."
    entities[frontend]["values"]["text"] = frontend_text
    entities[backend]["values"]["text"] = (
        "Устранил 3 ошибки в очереди «Заявки» на Go с помощью ключа идемпотентности и подключил панель на React через gRPC."
    )
    for item in entities.values():
        if item["type"] == "achievement" and item["id"] not in {frontend, backend}:
            item["values"]["text"] = "Устранил 4 ошибки в очереди «Заявки» с помощью ключа идемпотентности."
    draft, _, request = setup_adaptation(
        import_flow, (definition, source), "overreach", structure=prepared_structure(client, contracts[0]),
        preserve_experience=True,
    )
    project_name = project["values"]["name"]
    project = next(item for item in draft["document"]["entities"] if item["type"] == "project"
                   and item["values"]["name"] == project_name)
    frontend, backend = project["values"]["achievements"]
    prepared = prepare_adaptation(client, {**request, "role": "Golang разработчик", "profile": "monster"})
    plan = prepared["stages"][0]["input"]["plan"]
    document = plan["generation_document"]
    indexed = {item["id"]: item for item in document["entities"]}
    assert set(indexed) == {item["id"] for item in draft["document"]["entities"]} - {frontend}
    assert indexed[project["id"]]["values"]["achievements"] == [backend]
    assert indexed[project["id"]]["values"]["technologies"] == ["Go", "PostgreSQL", "WebSocket"]
    assert document["sources"] == draft["document"]["sources"]
    focus = plan["experience_focus"]
    assert [item["entity_id"] for item in focus["omitted_achievements"]] == [frontend]
    snapshot = client.get("/api/runs/snapshots/" + prepared["snapshot_id"]).json()["snapshot"]["body"]
    assert any(item["entity_id"] == project["id"] and item["purpose"] == "role_focus"
               for item in editable_fields(snapshot, plan))

    operation_id = prepared["operation_id"]
    path = f"/api/operations/{operation_id}"
    assert client.post(path + "/decisions", json=adaptation_decision(prepared, "approve")).is_success
    replies.append({"edits": [{"entity_id": project["id"], "field": "description", "value": "Сервис на Go.",
                              "reason": "Выделен серверный вклад."}],
                    "findings": [{"rule_id": "CR-006", "status": "pass", "message": "Сохранено достижение на Go."}]})
    assert worker.run_one()
    report = client.get(f"/api/adaptations/{operation_id}/review").json()["body"]
    assert report["status"] in {"pass", "weak"}
    assert any(item["entity_id"] == frontend and item["before"] == frontend_text and item["origin"] == "plan"
               and item["category"] == "experience" for item in report["changes"])
