"""Навигация из журнала импорта к черновику и принятой версии."""

from test_resume_import import acceptance, adaptation_decision, completed_draft, human_review, import_flow, read_draft


def test_journal_links_to_draft_until_input_version_is_accepted(import_flow, contracts):
    client, _, _, _ = import_flow
    draft = completed_draft(import_flow, contracts[1])
    path = f"/api/operations/{draft['parse_operation_id']}"
    reference = {"draft_id": draft["draft_id"], "source_artifact_id": draft["source_artifact_id"],
                 "version_id": None, "structural_status": draft["reports"]["deterministic"]["body"]["status"]}
    operation = client.get(path).json()
    assert operation["resume_import"] == reference
    assert operation["status"] == "waiting_decision"

    finished = client.post(path + "/decisions", json=adaptation_decision(operation, "accept"))
    assert finished.is_success, finished.text
    assert finished.json()["status"] == "succeeded"
    assert finished.json()["resume_import"] == reference
    assert client.get(f"/api/versions/{draft['draft_id']}").status_code == 404

    human_review(client, draft, "pass")
    accepted = acceptance(client, read_draft(client, draft["draft_id"]))
    assert accepted.is_success, accepted.text
    assert client.get(path).json()["resume_import"] == {**reference, "version_id": draft["draft_id"]}
