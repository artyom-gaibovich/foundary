"""Совместимость смысловых оценок при проверке адаптации."""

import pytest

from foundary.resumes.domain.adaptation_result import adaptation_result, restore_semantic_warnings
from foundary.resumes.infrastructure import adaptation_review
from test_resume_import import adaptation_decision, import_flow, prepare_adaptation, setup_adaptation


@pytest.fixture
def adaptation(contracts):
    definition, document = contracts[1]
    rule = {
        "rule_id": "CR-006", "statement": "Проверьте формулировки достижений.",
        "check_method": "llm", "severity": "required", "revision_id": definition["revision_id"],
    }
    snapshot = {"definition": definition, "source_document": document,
                "effective_rules": {"effective_rules": [{"rule": rule}]},
                "adaptation": {"lexicon": {"synonyms": {}, "whitelist_extra": []}}}
    plan = {"generation_document": document, "plan_id": "plan", "approval_hash": "confirmed",
            "channel1_skills": [], "channel2_terms": [], "inject": [], "gap": []}
    return snapshot, plan


@pytest.mark.parametrize(("model_status", "semantic_status"), [
    ("warning", "weak"), ("fail", "fail"), ("unknown", "not_run"),
])
def test_adaptation_preserves_warning_as_a_limitation(adaptation, model_status, semantic_status):
    snapshot, plan = adaptation
    payload = {"document": plan["generation_document"], "changes": [], "findings": [
        {"rule_id": "CR-006", "status": model_status, "message": "Проверьте конкретику результата."},
    ]}

    report = adaptation_result(snapshot, plan, payload)

    assert next(item for item in report["semantic"] if item["rule_id"] == "CR-006")["status"] == semantic_status
    assert (report["status"] == "fail") == (semantic_status in {"fail", "not_run"})


@pytest.mark.parametrize("findings", [[], [{"severity": "fail"}]])
def test_adaptation_restores_a_saved_warning_without_hiding_other_failures(adaptation, findings):
    snapshot, plan = adaptation
    report = adaptation_result(snapshot, plan, {
        "document": plan["generation_document"], "changes": [], "findings": [],
    })
    report["findings"] = findings
    warning = {"rule_id": "CR-006", "status": "warning", "message": "Проверьте конкретику результата."}

    recovered = restore_semantic_warnings(snapshot, report, [warning])

    assessment = next(item for item in recovered["semantic"] if item["rule_id"] == "CR-006")
    assert (assessment["status"], assessment["message"]) == ("weak", warning["message"])
    assert recovered["status"] == ("fail" if findings else "weak")
    assert recovered["findings"] == findings
    assert report["status"] == "fail"


def test_saved_warning_allows_acceptance_after_human_review(db, import_flow, contracts, monkeypatch):
    client, _, worker, replies = import_flow
    _, _, request = setup_adaptation(import_flow, contracts[0])
    plan = prepare_adaptation(client, request)
    operation_id = plan["operation_id"]
    operation_path = f"/api/operations/{operation_id}"
    review_path = f"/api/adaptations/{operation_id}/review"
    assert client.post(operation_path + "/decisions", json=adaptation_decision(plan, "approve")).is_success
    replies.append({"edits": [], "findings": [
        {"rule_id": "CR-006", "status": "warning", "message": "Проверьте формулировки достижений."},
    ]})
    with monkeypatch.context() as legacy:
        legacy.setattr(adaptation_review, "adaptation_result", lambda body, plan, payload: adaptation_result(
            body, plan, {**payload, "findings": []},
        ))
        assert worker.run_one()

    operation = client.get(operation_path).json()
    report = client.get(review_path).json()
    assert report["body"]["status"] == "weak"
    assert report["body"]["semantic"][0]["status"] == "weak"
    decision = adaptation_decision(operation, "accept")
    attempts = client.post(operation_path + "/decisions", json=decision)
    assert attempts.status_code == 409 and attempts.json()["code"] == "ADAPTATION_REVIEW_REQUIRED"
    human = client.post(review_path, json={"result_id": report["result_id"], "expected_revision": operation["revision"],
                                          "status": "weak", "reason": "Проверено с учётом замечания."})
    assert human.is_success, human.text
    accepted = client.post(operation_path + "/decisions", json=decision)
    assert accepted.is_success, accepted.text
    with db.connection() as conn:
        stored = conn.execute("SELECT body FROM adaptation_reviews WHERE result_id=%s", (report["result_id"],)).fetchone()
        assert stored["body"]["semantic"][0]["status"] == "not_run"
