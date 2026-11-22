"""Сквозные проверки исходных материалов и входной проверки резюме."""

import base64
from copy import deepcopy

from fastapi.testclient import TestClient
import pytest

from foundary.common import canonical, new_id
from foundary.runs.infrastructure.model_provider import OpenAIChatProvider
from foundary.runtime.api import create_app
from foundary.runtime.bootstrap import build_provider_worker, build_services

from test_domain import snapshot_body
from test_model_connections import save
from test_settings import AUDIT, profession


def client_for(db, files):
    return TestClient(create_app(build_services(db, files), readiness=lambda: None, storage_status=lambda: {}))


def upload(client, content, name="cv.txt", media_type="text/plain"):
    return client.post("/api/resume-imports", json={
        "original_name": name,
        "media_type": media_type,
        "content_base64": base64.b64encode(content).decode(),
        "candidate_label": "Пробный кандидат",
        "target": "Инженер",
    })


def test_restores_original_and_extraction_in_new_application(db, tmp_path):
    content = "Инженер\nОпыт работы".encode()
    with client_for(db, tmp_path) as client:
        response = upload(client, content, "../Резюме.txt")
        assert response.status_code == 201, response.text
        source = response.json()
        assert source["original_name"] == "../Резюме.txt"
        assert source["extraction"]["text"] == content.decode()
        assert source["extraction"]["parser"] == "foundary-txt/1"
    with client_for(db, tmp_path) as restarted:
        source_id = source["artifact_id"]
        assert restarted.get("/api/resume-imports/" + source_id).json() == {**source, "operations": []}
        assert restarted.get("/api/files/" + source_id).content == content
        assert restarted.get("/api/resume-imports").json()["sources"][0]["artifact_id"] == source_id
    assert [file.name for file in tmp_path.iterdir()] == [source_id]


def test_corrupted_source_is_kept_and_pasted_text_has_distinct_provenance(db, tmp_path):
    with client_for(db, tmp_path) as client:
        response = upload(client, b"%PDF-1.5\ninvalid", "cv.pdf", "application/pdf")
        assert response.status_code == 201, response.text
        original = response.json()
        assert original["extraction"]["code"] == "FILE_CONTENT_INVALID"
        source_id = original["artifact_id"]
        pasted = client.post("/api/resume-imports/text", json={"source_id": source_id, "text": "Специалист"})
        assert pasted.status_code == 201, pasted.text
        result = pasted.json()
        assert result["provenance"]["kind"] == "resume_pasted_text"
        assert result["provenance"]["pasted_from"] == source_id
        assert result["provenance"]["resume_id"] == original["provenance"]["resume_id"]
        assert client.get("/api/files/" + source_id).content == b"%PDF-1.5\ninvalid"


def test_upload_rejects_oversize_before_storing_anything(db, tmp_path):
    with client_for(db, tmp_path) as client:
        response = upload(client, b"a" * (10 * 1024**2 + 1))
        assert response.status_code == 413, response.text
        assert response.json()["code"] == "FILE_TOO_LARGE"
        assert client.get("/api/resume-imports").json() == {"sources": []}


@pytest.fixture
def import_flow(db, tmp_path, monkeypatch):
    master = tmp_path / "master.key"
    master.write_bytes(b"s" * 32)
    master.chmod(0o600)
    monkeypatch.setenv("FOUNDARY_MASTER_KEY_FILE", str(master))
    replies = []

    def respond(self, connection, instructions, prompt, deadline):
        return "OK" if prompt == "Ответь одним словом OK." else canonical(replies.pop(0))

    monkeypatch.setattr(OpenAIChatProvider, "_request", respond)
    client = client_for(db, tmp_path / "files")
    provider = save(client, "Проверочный исполнитель", "synthetic", "http://127.0.0.1:19001/v1/chat/completions")
    return client, provider, build_provider_worker(db, "import-test"), replies


def prepared_structure(client, contract, stage="active"):
    identity = new_id()
    response = client.put(f"/api/settings/workspaces/{identity}", json={
        **AUDIT, "kind": "profession", "stage": stage, "expected_revision_id": None,
        "body": profession(*deepcopy(contract)),
    })
    assert response.is_success, response.text
    return identity, response.json()["latest"]["revision_id"]


def start_parse(client, source, structure, provider, request_id=None):
    return client.post(f"/api/resume-imports/{source['artifact_id']}/parse", json={
        "profession_id": structure[0], "structure_revision_id": structure[1],
        "connection_id": provider["connection_id"], "request_id": request_id or new_id(),
    })


def test_parse_supports_gaps_and_rejects_unconfirmed_facts(import_flow, contracts):
    client, provider, worker, replies = import_flow
    source = upload(client, "Нина\nПреподаватель".encode()).json()
    structure = prepared_structure(client, contracts[1])
    request_id = new_id()
    for _ in range(2):
        response = start_parse(client, source, structure, provider, request_id)
        assert response.status_code == 201, response.text
        assert response.json() == {"operation_id": request_id}
    payload = {"document": {"sections": {"personal": ["person"]}, "entities": [
        {"id": "person", "type": "person", "values": {"name": "Нина", "role": "Преподаватель"}},
    ]}, "sources": [
        {"entity_id": "person", "field": "name", "quote": "Нина"},
        {"entity_id": "person", "field": "role", "quote": "Преподаватель"},
    ], "questions": ["Какие курсы вы вели?"]}
    replies.append(payload)
    assert worker.run_one()
    operations = client.get(f"/api/resume-imports/{source['artifact_id']}").json()["operations"]
    assert [operation["operation_id"] for operation in operations] == [request_id]
    response = client.get(f"/api/resume-imports/drafts/{operations[0]['draft_id']}")
    assert response.status_code == 200, response.text
    draft = response.json()
    assert draft["document"]["sections"]["courses"] == []
    assert draft["document"]["entities"][0]["id"] != "person"
    assert all(item["artifact_ref"] == source["artifact_id"] for item in draft["document"]["sources"])
    assert draft["questions"] == ["Какие курсы вы вели?"]
    assert any(gap["path"] == "sections.courses" for gap in draft["gaps"])

    another = start_parse(client, source, structure, provider).json()["operation_id"]
    reply = deepcopy(payload)
    reply["document"]["entities"][0]["values"]["name"] = "Лидия"
    replies.append(reply)
    assert worker.run_one()
    rejected = client.get(f"/api/operations/{another}").json()
    assert rejected["status"] == "failed"
    assert rejected["stages"][0]["error_code"] == "EXECUTOR_RESPONSE_INVALID"


def test_parse_requires_an_active_structure(import_flow, contracts):
    client, provider, _, _ = import_flow
    source = upload(client, b"Candidate").json()
    structure = prepared_structure(client, contracts[1], stage="draft")
    response = start_parse(client, source, structure, provider)
    assert response.status_code == 422, response.text
    assert response.json()["code"] == "STRUCTURE_NOT_READY"


def model_material(definition, document):
    fields = {kind: {field["key"]: field["type"] for field in schema["fields"]}
              for kind, schema in definition["types"].items()}
    payload = {"document": {"sections": document["sections"], "entities": []}, "sources": [], "questions": []}
    for entity in document["entities"]:
        payload["document"]["entities"].append({key: entity[key] for key in ("id", "type", "values")})
        for field, value in entity["values"].items():
            if fields[entity["type"]][field] in {"children", "reference"}:
                continue
            values = value if isinstance(value, list) else [value]
            payload["sources"].extend({"entity_id": entity["id"], "field": field, "quote": str(item)} for item in values)
    text = "\n".join(dict.fromkeys(citation["quote"] for citation in payload["sources"]))
    return text.encode(), payload


def completed_draft(import_flow, contract, *, weak_achievement=False):
    client, provider, worker, replies = import_flow
    definition, document = deepcopy(contract)
    achievements = (entry for entry in document["entities"] if entry["type"] == "achievement")
    for index, entity in enumerate(achievements, 1):
        entity["values"]["text"] = ("Повысил стабильность." if weak_achievement else
                                    f"Устранил {index} ошибки в очереди «Заявки» с помощью ключа идемпотентности.")
    projects = [entry for entry in document["entities"] if entry["type"] == "project"]
    if not weak_achievement and len(projects) > 1:
        projects[1]["values"]["technologies"] = ["Python"]
    content, payload = model_material(definition, document)
    source = upload(client, content).json()
    body = start_parse(client, source, prepared_structure(client, contract), provider)
    assert body.is_success, body.text
    replies.append(payload)
    assert worker.run_one()
    source = client.get(f"/api/resume-imports/{source['artifact_id']}").json()
    draft_id = source["operations"][0]["draft_id"]
    assert draft_id, client.get(f"/api/operations/{body.json()['operation_id']}").json()
    return read_draft(client, draft_id)


def read_draft(client, draft_id):
    response = client.get(f"/api/resume-imports/drafts/{draft_id}")
    assert response.is_success, response.text
    return response.json()


def human_review(client, draft, status):
    scores = [{"rule_id": rule["rule_id"], "status": status} for rule in draft["rules"] if rule["method"] == "human"]
    findings = [{"rule_id": score["rule_id"], "message": "Требуется уточнить контекст применения."}
                for score in scores if score["status"] != "pass"]
    response = client.post(f"/api/resume-imports/drafts/{draft['draft_id']}/human-review", json={
        "report_id": new_id(), "scores": scores, "findings": findings,
    })
    assert response.status_code == 201, response.text


def start_adaptation(client, draft, *, changed=False):
    snapshot_id, operation_id = new_id(), new_id()
    doc = deepcopy(draft["document"])
    if changed:
        doc["entities"][0]["values"]["name"] += " Редактирование"
    context = snapshot_body(draft["definition"], doc)
    saved = client.post("/api/runs/snapshots", json={
        "actor": "local_operator", "reason": "Проверка входного гейта", "operation_id": operation_id,
        "snapshot_id": snapshot_id, "body": context,
    })
    assert saved.is_success, saved.text
    return client.post("/api/operations", json={
        "actor": "local_operator", "reason": "Проверка входного гейта", "operation_id": operation_id,
        "snapshot_id": snapshot_id, "snapshot_hash": saved.json()["checksum"], "operation_type": "adaptation",
        "request_id": new_id(), "stages": [{"kind": "semantic_review", "title": "Проверка", "review": "report", "input": {}}],
    })


def acceptance(client, draft, *, acknowledge_weak=False, decision_id=None):
    return client.post(f"/api/resume-imports/drafts/{draft['draft_id']}/accept", json={
        "decision_id": decision_id or new_id(), "review_hash": draft["review_hash"], "acknowledge_weak": acknowledge_weak,
        "reason": "Принята проверенная исходная редакция",
    })


def test_it_checks_and_failed_gate_reject_adaptation(import_flow, contracts):
    client, _, _, _ = import_flow
    draft = completed_draft(import_flow, contracts[0], weak_achievement=True)
    assert draft["gate"] == "fail"
    methods = {rule["rule_id"]: rule["method"] for rule in draft["rules"]}
    assert methods["CR-006"] == "llm"
    assert methods["LOG-001"] == "human"
    deterministic = draft["reports"]["deterministic"]["body"]
    assert any(item["rule_id"] == "FX" and item["severity"] == "fail" for item in deterministic["findings"])
    assert not any(item["rule_id"] in {"CR-006", "LOG-001"} for item in deterministic["findings"])
    assert acceptance(client, draft).json()["code"] == "SOURCE_REVIEW_BLOCKED"
    blocked = start_adaptation(client, draft)
    assert blocked.status_code == 409, blocked.text
    assert blocked.json()["code"] == "SOURCE_REVIEW_BLOCKED"


def test_it_model_report_has_separate_provenance(import_flow, contracts):
    client, provider, worker, replies = import_flow
    draft = completed_draft(import_flow, contracts[0])
    assert draft["gate"] == "not_run", draft["reports"]
    path = f"/api/resume-imports/drafts/{draft['draft_id']}"
    response = client.post(path + "/reviews", json={"connection_id": provider["connection_id"], "request_id": new_id()})
    assert response.is_success, response.text
    replies.append({"scores": [{"rule_id": "CR-006", "status": "weak"}], "findings": [
        {"rule_id": "CR-006", "message": "Уточните результат для пользователя."},
    ]})
    assert worker.run_one()
    human_review(client, draft, "pass")
    draft = read_draft(client, draft["draft_id"])
    assert draft["gate"] == "weak", draft
    assert draft["reports"]["llm"]["body"]["findings"][0]["rule_id"] == "CR-006"
    assert draft["reports"]["llm"]["body"]["executor"]["connection_id"] == provider["connection_id"]
    assert draft["reports"]["human"]["actor"] == "local_operator"
    assert draft["reports"]["deterministic"]["body"]["status"] == "pass"


def test_review_edit_and_accept_are_bound_to_revision(import_flow, contracts):
    client, _, _, _ = import_flow
    initial = completed_draft(import_flow, contracts[1])
    assert initial["reports"]["deterministic"]["body"]["status"] == "pass"
    assert initial["gate"] == "not_run"
    human_review(client, initial, "weak")
    weak = read_draft(client, initial["draft_id"])
    assert weak["gate"] == "weak"
    assert weak["reports"]["human"]["body"]["findings"]
    assert acceptance(client, weak).json()["code"] == "SOURCE_LIMITS_UNCONFIRMED"
    decision_id = new_id()
    for _ in range(2):
        response = acceptance(client, weak, acknowledge_weak=True, decision_id=decision_id)
        assert response.is_success, response.text
        version_id = response.json()["version_id"]
    assert start_adaptation(client, weak).is_success
    assert start_adaptation(client, weak, changed=True).json()["code"] == "SOURCE_REVIEW_BLOCKED"

    version = client.get(f"/api/versions/{version_id}").json()
    entities = [{key: entity[key] for key in ("id", "type", "values")} for entity in deepcopy(weak["document"]["entities"])]
    entities[0]["values"]["name"] = "Уточнённое имя"
    changed = client.post(f"/api/resume-imports/drafts/{weak['draft_id']}/revisions", json={
        "sections": weak["document"]["sections"], "entities": entities,
    })
    assert changed.status_code == 201, changed.text
    revised = read_draft(client, changed.json()["draft_id"])
    assert revised["parent_version_id"] == version_id
    assert revised["gate"] == "not_run" and "human" not in revised["reports"]
    assert [entry["id"] for entry in revised["document"]["entities"]] == [entry["id"] for entry in entities]
    assert revised["document"]["sources"][-1]["kind"] == "operator_edit"
    assert client.get(f"/api/versions/{version_id}").json() == version
    human_review(client, revised, "pass")
    revised = read_draft(client, revised["draft_id"])
    assert revised["gate"] == "pass"
    assert acceptance(client, revised).json()["version_id"] == revised["draft_id"]
