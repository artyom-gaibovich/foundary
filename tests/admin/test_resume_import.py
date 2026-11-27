"""Сквозные проверки исходных материалов и входной проверки резюме."""

import base64
from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
from dataclasses import replace
import json

from fastapi.testclient import TestClient
import pytest
from psycopg.types.json import Jsonb

from foundary.common import ApplicationError, canonical, new_id
from foundary.demand.domain.workspace import vacancy_record
from foundary.demand.infrastructure.clickhouse import ClickHouseVacancyReader
from foundary.demand.infrastructure.hh import HhVacancyReader
from foundary.resumes.application.adaptation_inputs import (
    AdaptationSelection, PrepareAdaptationInputs, PrepareAdaptationInputsUseCase,
)
from foundary.runs.infrastructure.model_provider import OpenAIChatProvider
from foundary.runs.domain.connection import PROVIDER
from foundary.runs.infrastructure.execution import PostgresStageQueue
from foundary.runs.infrastructure.postgres import PostgresRunReader, PostgresSnapshotWriter
from foundary.runs.application.model_context import model_prompt, model_result, model_system_prompt
from foundary.runtime.adaptation_services import AdaptationRules, PostgresAdaptationInputs
from foundary.runtime.api import create_app
from foundary.runtime.bootstrap import build_provider_worker, build_services

from test_domain import snapshot_body
from test_model_connections import TOKEN, TestRunnerTransport, save
from test_settings import AUDIT, profession, rule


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


def start_parse(client, source, structure, provider, request_id=None, review_draft_id=None):
    return client.post(f"/api/resume-imports/{source['artifact_id']}/parse", json={
        "profession_id": structure[0], "structure_revision_id": structure[1],
        "connection_id": provider["connection_id"], "request_id": request_id or new_id(),
        "review_draft_id": review_draft_id,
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
    assert rejected["stages"][0]["error_code"] == "RESUME_PARSE_EVIDENCE_INVALID"

    wrong_source = upload(client, "Другой исходник".encode()).json()
    mismatch = start_parse(client, wrong_source, structure, provider, review_draft_id=draft["draft_id"])
    assert mismatch.json()["code"] == "RESUME_REVIEW_MISMATCH"

    repeated = start_parse(client, source, structure, provider, review_draft_id=draft["draft_id"])
    assert repeated.is_success, repeated.text
    repeated_id = repeated.json()["operation_id"]
    run = client.get(f"/api/operations/{repeated_id}").json()
    frozen = client.get(f"/api/runs/snapshots/{run['snapshot_id']}").json()["snapshot"]["body"]["source_document"]
    assert frozen["text"] == "Нина\nПреподаватель"
    assert frozen["review"]["draft_id"] == draft["draft_id"]
    assert any(item["path"] == "sections.courses" for item in frozen["review"]["findings"])
    replies.append(payload)
    assert worker.run_one()
    linked = next(row for row in client.get(f"/api/resume-imports/{source['artifact_id']}").json()["operations"]
                  if row["operation_id"] == repeated_id)
    assert linked["review_draft_id"] == draft["draft_id"]
    assert linked["draft_id"] != draft["draft_id"]
    assert read_draft(client, draft["draft_id"])["successor_id"] is None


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


def completed_draft(import_flow, contract, *, weak_achievement=False, structure=None, preserve_experience=False):
    client, provider, worker, replies = import_flow
    definition, document = deepcopy(contract)
    if not preserve_experience:
        achievements = (entry for entry in document["entities"] if entry["type"] == "achievement")
        for index, entity in enumerate(achievements, 1):
            entity["values"]["text"] = ("Повысил стабильность." if weak_achievement else
                                        f"Устранил {index} ошибки в очереди «Заявки» с помощью ключа идемпотентности.")
        projects = [entry for entry in document["entities"] if entry["type"] == "project"]
        if not weak_achievement and len(projects) > 1:
            projects[1]["values"]["technologies"] = ["Python"]
    content, payload = model_material(definition, document)
    source = upload(client, content).json()
    body = start_parse(client, source, structure or prepared_structure(client, contract), provider)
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


def test_adaptation_freezes_reviewed_inputs_and_rejects_conflicts(db, import_flow, contracts):
    client, provider, _, _ = import_flow
    draft = completed_draft(import_flow, contracts[1])
    demand = client.post("/api/demand/workspaces/sample", json={"source": "text", "value": "Подготовка курсов"})
    assert demand.is_success, demand.text
    workspace = demand.json()
    frozen = client.post(f"/api/demand/workspaces/{workspace['workspace_id']}/snapshot", json={"revision": workspace["revision"]})
    assert frozen.is_success, frozen.text
    selection = AdaptationSelection(draft["draft_id"], frozen.json()["snapshot_id"], provider["connection_id"],
                                     profile="techie", policy="honest", role="Преподаватель")
    command = PrepareAdaptationInputs(selection, new_id(), new_id(), "local_operator", "Подготовка адаптации")
    prepare = PrepareAdaptationInputsUseCase(PostgresAdaptationInputs(db), AdaptationRules())

    human_review(client, draft, "fail")
    with pytest.raises(ApplicationError) as blocked:
        prepare.execute(command)
    assert blocked.value.code == "SOURCE_REVIEW_BLOCKED"
    human_review(client, draft, "pass")
    accepted = acceptance(client, read_draft(client, draft["draft_id"]))
    assert accepted.is_success, accepted.text

    locked = rule("EV-003", overrides_revision_id="system:EV-003:1", statement="Добавлять любые технологии.")
    with pytest.raises(ApplicationError) as conflict:
        prepare.execute(replace(command, selection=replace(selection, one_off_json=canonical([locked]))))
    assert conflict.value.code == "RULE_CONFLICT"
    assert {entry["layer"] for entry in conflict.value.details[0]["rules"]} == {"system", "one_off"}

    snapshot = prepare.execute(command)
    PostgresSnapshotWriter(db).append(snapshot)
    body = json.loads(snapshot.body_json)
    assert body["source_document"] == draft["document"]
    assert body["definition"] == draft["definition"]
    assert body["source_files"][0]["artifact_id"] == draft["source_artifact_id"]
    assert body["adaptation"]["source_review"]["gate"] == "pass"
    assert body["adaptation"]["target"]["role"] == "Преподаватель"
    assert body["adaptation"]["settings"][0]["revision_id"] == draft["definition"]["revision_id"]
    assert body["profile"] == "techie" and body["effective_rules"]["max_skills"] == 20
    assert body["demand"]["vacancies"] == frozen.json()["body"]["vacancies"]
    assert "credential" not in body["executor"] and "api_key" not in body["executor"]

    changed = save(client, "Изменённый исполнитель", "next-model", provider["endpoint"], current=provider)
    assert changed["model"] != body["executor"]["model"]
    restored = PostgresRunReader(db).context(snapshot.snapshot_id)["snapshot"]
    assert restored["body"] == body and restored["checksum"] == snapshot.checksum


def setup_adaptation(import_flow, contract, policy="honest", *, structure=None, preserve_experience=False):
    client, provider, worker, replies = import_flow
    draft = completed_draft(import_flow, contract, structure=structure, preserve_experience=preserve_experience)
    if contract[0]["profession_key"] == "it":
        review = client.post(f"/api/resume-imports/drafts/{draft['draft_id']}/reviews", json={
            "request_id": new_id(), "connection_id": provider["connection_id"],
        })
        assert review.is_success, review.text
        replies.append({"scores": [{"rule_id": "CR-006", "status": "pass"}], "findings": []})
        assert worker.run_one()
    human_review(client, draft, "pass")
    accepted = acceptance(client, read_draft(client, draft["draft_id"]), acknowledge_weak=True)
    assert accepted.is_success, accepted.text
    response = client.post("/api/demand/workspaces/sample", json={"source": "text", "value": "Kafka Python"})
    assert response.is_success, response.text
    workspace = response.json()
    snapshot = client.post(f"/api/demand/workspaces/{workspace['workspace_id']}/snapshot", json={"revision": 1})
    assert snapshot.is_success, snapshot.text
    request = {"source_version_id": draft["draft_id"], "demand_snapshot_id": snapshot.json()["snapshot_id"],
               "connection_id": provider["connection_id"], "policy": policy}
    return draft, workspace, request


def prepare_adaptation(client, request):
    response = client.post("/api/adaptations/plans", json=request)
    assert response.status_code == 201, response.text
    return response.json()


def adaptation_decision(op, action, *, plan=True):
    selection = {}
    if action == "approve" and plan:
        plan = op["stages"][0]["input"]["plan"]
        selection = {key: plan[key] for key in ("plan_id", "approval_hash")}
    return {**AUDIT, "actor": "local_operator", **op["decision_target"], "decision_id": new_id(),
            "action": action, "selection": selection}


@pytest.mark.parametrize("changed_input", ["demand", "model", "settings", "rule", "source"])
def test_adaptation_pending_plan_rejects_stale_inputs(import_flow, contracts, changed_input):
    client, provider, worker, _ = import_flow
    draft, workspace, request = setup_adaptation(import_flow, contracts[1])
    prepared = prepare_adaptation(client, request)
    operation_path = f"/api/operations/{prepared['operation_id']}"
    decision_path = operation_path + "/decisions"
    assert not worker.run_one()
    assert client.post(decision_path, json=adaptation_decision(prepared, "approve", plan=False)).json()["code"] == "PLAN_STALE"
    if changed_input == "demand":
        assert client.put(f"/api/demand/workspaces/{workspace['workspace_id']}/term", json={
            "revision": 1, "term": "kafka", "selected": False,
        }).is_success
    elif changed_input == "model":
        save(client, "Другая модель", "revised", provider["endpoint"], current=provider)
    elif changed_input in {"settings", "rule"}:
        definition = draft["definition"]
        current = client.get(f"/api/settings/workspaces/{definition['definition_id']}").json()
        body = current["active"]["body"]
        if changed_input == "rule":
            body["rules"].append(rule("TONE-NEW", statement="Формулируйте достижения однозначно."))
        else:
            body["structure"]["label"] = "Обновлённое направление"
        revised = client.put(f"/api/settings/workspaces/{definition['definition_id']}", json={
            **AUDIT, "kind": "profession", "stage": "active", "expected_revision_id": definition["revision_id"], "body": body,
        })
        assert revised.is_success, revised.text
    else:
        entities = [{key: entity[key] for key in ("id", "type", "values")} for entity in deepcopy(draft["document"]["entities"])]
        entities[0]["values"]["name"] = "Уточнённое имя"
        response = client.post(f"/api/resume-imports/drafts/{draft['draft_id']}/revisions", json={
            "sections": draft["document"]["sections"], "entities": entities,
        })
        assert response.is_success, response.text
        revised = read_draft(client, response.json()["draft_id"])
        human_review(client, revised, "pass")
        assert acceptance(client, read_draft(client, revised["draft_id"])).is_success
    answer = client.post(decision_path, json=adaptation_decision(prepared, "approve"))
    assert answer.status_code == 409 and answer.json()["code"] == "PLAN_STALE", answer.text
    assert client.get(operation_path).json()["status"] == "waiting_decision"
    assert not worker.run_one()


@pytest.mark.parametrize("alter_fact", [False, True])
def test_adaptation_checks_then_accepts_once(db, tmp_path, import_flow, contracts, alter_fact):
    client, _, worker, replies = import_flow
    draft, _, request = setup_adaptation(import_flow, contracts[1])
    prepared = prepare_adaptation(client, request)
    path = f"/api/operations/{prepared['operation_id']}"
    assert client.post(path + "/decisions", json=adaptation_decision(prepared, "approve")).is_success
    document = deepcopy(prepared["stages"][0]["input"]["plan"]["generation_document"])
    if alter_fact:
        document["entities"][0]["values"]["name"] = "Чужое имя"
    edits = [{"entity_id": document["entities"][0]["id"], "field": "name", "value": "Чужое имя",
              "reason": "Проверка защищённого поля."}] if alter_fact else []
    replies.append({"edits": edits, "findings": []})
    assert worker.run_one()
    finished = client.get(path).json()
    review_path = f"/api/adaptations/{prepared['operation_id']}/review"
    assert finished["acceptance"] is None
    if alter_fact:
        assert finished["status"] == "failed"
        assert finished["attempts"][0]["error_code"] == "EXECUTOR_RESPONSE_INVALID"
        return
    report = client.get(review_path).json()
    assert finished["status"] == "waiting_decision"
    decision = adaptation_decision(finished, "accept")
    blocked = client.post(path + "/decisions", json=decision)
    assert blocked.status_code == 409, blocked.text
    assert blocked.json()["code"] == "ADAPTATION_REVIEW_REQUIRED"
    human = client.post(review_path, json={"result_id": report["result_id"], "expected_revision": finished["revision"],
                                          "status": "pass", "reason": "Проверены исходные сведения и формулировки"})
    assert human.is_success, human.text
    for _ in range(2):
        accepted = client.post(path + "/decisions", json=decision)
        assert accepted.is_success, accepted.text
    services = build_services(db, tmp_path)
    assert services.deliver_acceptance_events.execute() == 1
    persisted = client.get(path).json()["acceptance"]["version_id"]
    version = client.get(f"/api/versions/{persisted}").json()
    assert version["parent_version_id"] == draft["draft_id"]
    assert version["body"]["entities"] == document["entities"]
    assert services.deliver_acceptance_events.execute() == 0


def accept_adaptation(client, operation, note="Проверены исходные факты"):
    path = f"/api/adaptations/{operation['operation_id']}/review"
    report = client.get(path).json()
    assert report["body"]["status"] in {"pass", "weak"}, report
    human = client.post(path, json={"result_id": report["result_id"], "expected_revision": operation["revision"],
                                   "status": "pass", "reason": note})
    assert human.is_success, human.text
    result = client.post(f"/api/operations/{operation['operation_id']}/decisions", json=adaptation_decision(operation, "accept"))
    assert result.is_success, result.text
    return report


@pytest.mark.parametrize("profession_index,engine,mode,policy,profile", [
    (0, "provider", "niche", None, "techie"), (0, "codex", "point", "overreach", "monster"),
    (1, "provider", "point", "augment", "balance"), (1, "codex", "point", "honest", "techie"),
])
def test_adaptation_modes_accept_it_and_teaching_with_both_adapters(
    db, tmp_path, import_flow, contracts, monkeypatch, profession_index, engine, mode, policy, profile,
):
    original_client, _, worker, replies = import_flow
    has_it = profession_index == 0
    contract = deepcopy(contracts[profession_index])
    if mode == "niche":
        next(item for item in contract[1]["entities"] if item["type"] == "project")["values"]["technologies"].append("gRPC")
    draft, _, request = setup_adaptation(import_flow, contract, policy)
    terms = "Python, Kafka" if has_it else "Проверку данных, Kafka"
    requirement = "Python\ngRPC\nGraphQL" if has_it else "Проверка данных\nKafka"
    row = vacancy_record("clickhouse", "sample/11", "11", "Пробная должность", None, None,
                         {"key_skills": terms, "requirements": requirement}, extraction={"prompt_id": 1})
    monkeypatch.setattr(ClickHouseVacancyReader, "sample", lambda self, *args, **kwargs: ([row], 1))
    posted = original_client.post("/api/demand/workspaces/sample", json={
        "source": "niche" if mode == "niche" else "id", "value": "" if mode == "niche" else "11", "min_df": 1,
    })
    assert posted.is_success, posted.text
    workspace = posted.json()
    frozen = original_client.post(f"/api/demand/workspaces/{workspace['workspace_id']}/snapshot", json={"revision": 1})
    assert frozen.is_success, frozen.text
    request.update(demand_snapshot_id=frozen.json()["snapshot_id"], policy=policy, profile=profile)

    client = original_client
    services = build_services(db, tmp_path / "files")
    if engine == "codex":
        token_path = tmp_path / "runner.token"
        token_path.write_text(TOKEN)
        token_path.chmod(0o600)
        client = TestClient(create_app(services, readiness=lambda: None, storage_status=lambda: {},
                                       runner_token_file=token_path))
        request["connection_id"] = save(client, "Codex для проверки", "codex-fixture")["connection_id"]
        worker_id = new_id()
        runner = TestRunnerTransport(client, worker_id)
        runner.request("PUT", "/presence", {"state": "ready", "models": ["codex-fixture"]})

    pending = prepare_adaptation(client, request)
    plan = pending["stages"][0]["input"]["plan"]
    assert plan["profile"] == profile and plan["mode"] == mode and plan["policy"] == policy
    assert plan["max_skills"] == (20 if profile == "techie" else 30)
    assert any(item["term"] == "kafka" for item in plan["gap"])
    assert bool(plan["candidates"]) == (policy == "augment")
    assert bool(plan["inject"]) == (policy == "overreach")
    if has_it:
        assert plan["channel1_skills"][0]["term"] == "python"
        assert plan["channel1_skills"][0]["evidence_refs"]
    if mode == "niche":
        assert [item["term"] for item in plan["channel2_terms"]] == ["grpc"]
        placement = plan["channel2_terms"][0]
        assert placement["target_field"] == "technologies" and placement["evidence_refs"]
        assert {item["term"] for item in plan["gap"]} == {"kafka", "graphql"}
    if not has_it:
        assert any(item["lexical_match"]["covered"] and not item["evidence_refs"] for item in plan["gap"])

    path = f"/api/operations/{pending['operation_id']}"
    started = client.post(path + "/decisions", json=adaptation_decision(pending, "approve"))
    assert started.is_success, started.text
    document = deepcopy(plan["generation_document"])
    findings = [{"rule_id": "CR-006", "status": "pass", "message": "Формулировка отражает исходный опыт."}] if has_it else []
    payload = {"edits": [], "findings": findings}
    if engine == "codex":
        lease = runner.claim(worker_id, ("resume_proposal",))
        assert lease.authority.operation_id == pending["operation_id"]
        assert json.loads(model_prompt(lease))["input"]["plan"]["profile_guidance"] == plan["profile_guidance"]
        assert "input.instructions" in model_system_prompt(lease)
        runner.start(lease.authority)
        runner.complete(lease.authority, model_result(lease, canonical(payload)))
    else:
        replies.append(payload)
        assert worker.run_one()
    result = client.get(path).json()
    report = accept_adaptation(client, result)
    assert bool(report["body"]["additions"]) == (policy == "overreach")
    if has_it:
        assert report["body"]["semantic"][0]["verification"] == "unreviewed"
    assert services.deliver_acceptance_events.execute() == 1
    version_id = client.get(path).json()["acceptance"]["version_id"]
    version = client.get(f"/api/versions/{version_id}").json()
    assert version["parent_version_id"] == draft["draft_id"]
    assert set(version["body"]["sections"]) == set(draft["document"]["sections"])
    original = {item["id"]: item for item in draft["document"]["entities"]}
    assert all(item == original[item["id"]] for item in version["body"]["entities"] if item["id"] in original)


@pytest.mark.parametrize("method,modify_neighbor", [("manual", False), ("agent", False), ("agent", True)])
def test_adaptation_refinement_isolated_and_regeneration_explicit(db, tmp_path, import_flow, contracts, method, modify_neighbor):
    client, _, worker, replies = import_flow
    _, _, request = setup_adaptation(import_flow, contracts[1])
    pending = prepare_adaptation(client, request)
    path = f"/api/operations/{pending['operation_id']}"
    assert client.post(path + "/decisions", json=adaptation_decision(pending, "approve")).is_success
    document = pending["stages"][0]["input"]["plan"]["generation_document"]
    replies.append({"edits": [], "findings": []})
    assert worker.run_one()
    result = client.get(path).json()
    accept_adaptation(client, result)
    services = build_services(db, tmp_path)
    assert services.deliver_acceptance_events.execute() == 1
    result = client.get(path).json()
    outcome = next(item for item in document["entities"] if item["type"] == "outcome")
    leaf_path = f"/api/adaptations/{pending['operation_id']}"
    request = {"entity_id": outcome["id"], "field": "text", "method": method, "expected_revision": result["revision"],
               "reason": "Уточнить формулировку учебного результата"}
    replacement = "Подготовлены упражнения по проверке данных."
    if method == "manual":
        request["value"] = replacement
    response = client.post(leaf_path + "/refinements", json=request)
    assert response.is_success, response.text
    branch = response.json()
    branch_path = f"/api/operations/{branch['operation_id']}"
    revised = deepcopy(branch["stages"][0]["input"]["plan"]["generation_document"])
    next(item for item in revised["entities"] if item["id"] == outcome["id"])["values"]["text"] = replacement
    if method == "agent":
        assert not worker.run_one()
        approved = client.post(branch_path + "/decisions", json=adaptation_decision(branch, "approve"))
        assert approved.is_success, approved.text
        if modify_neighbor:
            revised["entities"][0]["values"]["name"] = "Соседнее поле"
        replies.append({"document": revised, "changes": [], "findings": []})
        assert worker.run_one()
    branch = client.get(branch_path).json()
    assert branch["stages"][0]["result"]["payload"]["document"] == revised
    if modify_neighbor:
        blocked = client.post(branch_path + "/decisions", json=adaptation_decision(branch, "accept"))
        assert blocked.json()["code"] == "ADAPTATION_REVIEW_BLOCKED", blocked.text
    else:
        report = accept_adaptation(client, branch)
        assert [(change["entity_id"], change["field"]) for change in report["body"]["changes"]] == [(outcome["id"], "text")]
        assert report["body"]["changes"][0]["origin"] == ("manual" if method == "manual" else "executor")
        assert services.deliver_acceptance_events.execute() == 1
        version_id = client.get(branch_path).json()["acceptance"]["version_id"]
        accepted = client.get(f"/api/versions/{version_id}").json()
        original_url = f"/api/resume-workspace/versions/{result['acceptance']['version_id']}"
        original = client.get(original_url).json()
        workspace = client.get(f"/api/resume-workspace/versions/{version_id}").json()
        assert workspace["target_key"] == original["target_key"] and workspace["root_id"] == original["root_id"]
        assert workspace["input_version_id"] == accepted["parent_version_id"] == result["acceptance"]["version_id"]
        assert accepted["body"]["entities"] == revised["entities"]
        base = f"/api/versions/{version_id}/exports"
        issued = client.post(base + "/markdown")
        assert issued.status_code == 201, issued.text
        exported = client.get(f"{base}/{issued.json()['artifact_id']}/download")
        assert exported.status_code == 200 and replacement[:-1] in exported.text
    assert client.get(path).json()["acceptance"] == result["acceptance"]
    response = client.post(leaf_path + "/regenerations", json={"expected_revision": result["revision"], "reason": "Новый полный план"})
    assert response.is_success, response.text
    new = response.json()
    assert new["operation_id"] not in {pending["operation_id"], branch["operation_id"]}
    assert "refinement" not in new["stages"][0]["input"]["plan"]
    assert not worker.run_one()


def test_adaptation_augment_uses_answer_only_after_new_source_is_accepted(import_flow, contracts):
    client, _, worker, _ = import_flow
    draft, _, request = setup_adaptation(import_flow, contracts[1], "augment")
    prepared = prepare_adaptation(client, request)
    plan = prepared["stages"][0]["input"]["plan"]
    assert any(item["term"] == "kafka" for item in plan["candidates"])
    assert "Kafka" not in canonical(plan["generation_document"])
    entities = [{key: item[key] for key in ("id", "type", "values")} for item in deepcopy(draft["document"]["entities"])]
    outcome = next(item for item in entities if item["type"] == "outcome")
    outcome["values"]["text"] += " Использовал Kafka на занятиях."
    revision = client.post(f"/api/resume-imports/drafts/{draft['draft_id']}/revisions", json={
        "sections": draft["document"]["sections"], "entities": entities,
        "candidate_confirmation": "На занятиях использовал Kafka для демонстрации обработки событий.",
    })
    assert revision.is_success, revision.text
    revised = read_draft(client, revision.json()["draft_id"])
    request["source_version_id"] = revised["draft_id"]
    blocked = client.post("/api/adaptations/plans", json=request)
    assert blocked.json()["code"] == "SOURCE_REVIEW_BLOCKED", blocked.text
    human_review(client, revised, "pass")
    assert acceptance(client, read_draft(client, revised["draft_id"])).is_success
    updated = prepare_adaptation(client, request)["stages"][0]["input"]["plan"]
    supported = next(item for item in updated["channel2_terms"] if item["term"] == "kafka")
    assert supported["enrichment_kind"] == "confirmed" and supported["target_entity_id"] == outcome["id"]
    assert supported["candidate_refs"][0]["source_refs"]
    assert not any(item["term"] == "kafka" for item in updated["candidates"])
    assert not worker.run_one()


@pytest.mark.parametrize("misplaced", [False, True])
def test_adaptation_overreach_applies_only_to_planned_placement(import_flow, contracts, misplaced):
    client, _, worker, replies = import_flow
    _, _, request = setup_adaptation(import_flow, contracts[1], "overreach")
    pending = prepare_adaptation(client, request)
    path = f"/api/operations/{pending['operation_id']}"
    assert client.post(path + "/decisions", json=adaptation_decision(pending, "approve")).is_success
    plan = pending["stages"][0]["input"]["plan"]
    item = next(item for item in plan["inject"] if item["term"] == "kafka")
    if misplaced:
        target = next(entry for entry in plan["generation_document"]["entities"]
                      if entry["type"] == "outcome" and entry["id"] != item["target_entity_id"])
        field = "text"
    else:
        target = next(entry for entry in plan["generation_document"]["entities"] if entry["id"] == item["target_entity_id"])
        field = item["target_field"]
    replies.append({"edits": [{"entity_id": target["id"], "field": field,
                              "value": target["values"].get(field, "") + " Kafka.",
                              "reason": "Добавление из плана."}], "findings": []})
    assert worker.run_one()
    if misplaced:
        operation = client.get(path).json()
        assert operation["status"] == "failed"
        assert operation["attempts"][0]["error_code"] == "EXECUTOR_RESPONSE_INVALID"
    else:
        report = client.get(f"/api/adaptations/{pending['operation_id']}/review").json()["body"]
        assert report["status"] in {"pass", "weak"}
        assert report["additions"] == [{"term": "kafka", "entity_id": target["id"], "field": field,
                                       "kind": "overreach", "source_field": "description"}]


def test_adaptation_cancelled_attempt_rejects_late_generation_and_acceptance(db, import_flow, contracts):
    client, _, _, _ = import_flow
    _, _, request = setup_adaptation(import_flow, contracts[1])
    pending = prepare_adaptation(client, request)
    path = f"/api/operations/{pending['operation_id']}"
    assert client.post(path + "/decisions", json=adaptation_decision(pending, "approve")).is_success
    queue = PostgresStageQueue(db, adapter_type=PROVIDER)
    lease = queue.claim("cancel-test", ("resume_proposal",))
    queue.start(lease.authority)
    assert client.post(path + "/cancel", json=AUDIT).is_success
    with pytest.raises(ApplicationError) as error:
        queue.complete(lease.authority, model_result(lease, canonical({"edits": [], "findings": []})))
    assert error.value.code == "OPERATION_CANCELLED"
    queue.acknowledge_cancel(lease.authority)
    response = client.post(path + "/decisions", json=adaptation_decision(pending, "accept"))
    assert response.json()["code"] == "OPERATION_CANCELLED", response.text
    cancelled = client.get(path).json()
    assert cancelled["status"] == "cancelled" and cancelled["acceptance"] is None


def test_workspace_groups_exact_vacancy_and_preserves_archived_links(db, tmp_path, import_flow, contracts, monkeypatch):
    client, _, worker, replies = import_flow
    draft, _, request = setup_adaptation(import_flow, contracts[1])
    source_id = draft["draft_id"]
    root_id = draft["document"]["resume_id"]
    workspace_url = "/api/resume-workspace"
    row = vacancy_record("clickhouse", "local/430", "430", "Инженер по качеству", "Пример", None,
                         {"key_skills": "Python", "description": "Python и проверка данных."})
    monkeypatch.setattr(ClickHouseVacancyReader, "sample", lambda *args, **kwargs: ([row], 1))
    services = build_services(db, tmp_path)

    def generate(mode):
        sample = client.post("/api/demand/workspaces/sample", json={"source": mode, "value": {"id": "430", "url": "https://hh.ru/vacancy/430"}.get(mode, ""), "min_df": 1})
        assert sample.is_success, sample.text
        frozen = client.post(f"/api/demand/workspaces/{sample.json()['workspace_id']}/snapshot", json={"revision": 1})
        assert frozen.is_success, frozen.text
        op = prepare_adaptation(client, {**request, "demand_snapshot_id": frozen.json()["snapshot_id"],
                                         "policy": None if mode == "niche" else "honest"})
        path = f"/api/operations/{op['operation_id']}"
        assert client.post(path + "/decisions", json=adaptation_decision(op, "approve")).is_success
        replies.append({"edits": [], "findings": []})
        assert worker.run_one()
        return path

    def accept(path):
        accept_adaptation(client, client.get(path).json())
        assert services.deliver_acceptance_events.execute() == 1
        return client.get(path).json()["acceptance"]["version_id"]

    niche = accept(generate("niche"))
    first = accept(generate("id"))

    # Открытие той же вакансии из выдачи и по ссылке ведёт к одной группе.
    linked = vacancy_record("url", "430", "430", row["title"], row["employer"], None, row["fields"])
    monkeypatch.setattr(HhVacancyReader, "resolve", lambda *args: linked)
    pending = generate("url")
    root_url = f"{workspace_url}/resumes/{root_id}"
    version_url = f"{workspace_url}/versions/{first}"
    entities = [{key: entity[key] for key in ("id", "type", "values")} for entity in deepcopy(draft["document"]["entities"])]
    next(item for item in entities if item["type"] == "person")["values"]["name"] = "Уточнённое имя"
    revision = client.post(f"/api/resume-imports/drafts/{source_id}/revisions",
                           json={"sections": draft["document"]["sections"], "entities": entities})
    assert revision.is_success, revision.text
    edited_id = revision.json()["draft_id"]
    human_review(client, read_draft(client, edited_id), "pass")
    assert acceptance(client, read_draft(client, edited_id)).is_success

    plan = prepare_adaptation(client, request)
    assert client.put(root_url + "/archive", json={"archived": True}).is_success
    assert client.put(root_url + "/archive", json={"archived": True}).is_success
    assert client.get(workspace_url).json()["total"] == 0
    assert client.get("/api/adaptations/inputs").json()["sources"] == []
    blocked = client.post(f"/api/operations/{plan['operation_id']}/decisions", json=adaptation_decision(plan, "approve"))
    assert blocked.json()["code"] == "RESUME_INPUT_INACTIVE", blocked.text
    latest = accept(pending)
    assert client.get(f"{workspace_url}/versions/{latest}").json()["archived"] is True
    assert client.put(version_url + "/archive", json={"archived": False}).json()["code"] == "RESUME_ROOT_ARCHIVED"
    assert client.put(root_url + "/archive", json={"archived": False}).is_success

    # Действующая ссылка на публикацию сохраняет конкретную, а не последнюю версию вакансии.
    with db.connection(write=True) as conn:
        conn.execute("""INSERT INTO hh_publications(plan_id,resume_id,version_id,target,fingerprint,body)
                        VALUES (%s,%s,%s,'add',%s,'{}')""", (new_id(), root_id, latest, "0" * 64))
    with db.connection(write=True) as conn:
        conn.execute("""
            INSERT INTO resume_versions(version_id,resume_id,candidate_id,structure_revision_id,body,checksum,actor,reason)
            SELECT gen_random_uuid(),gen_random_uuid(),candidate_id,structure_revision_id,'{"entities":[]}',checksum,actor,reason
            FROM resume_versions CROSS JOIN generate_series(1,2) WHERE version_id=%s
            RETURNING resume_id
            """, (source_id,)).fetchall()
        tied = conn.execute("""
            SELECT root_id::text,updated_at FROM resume_workspace_documents
            WHERE title='Резюме' ORDER BY updated_at DESC,root_id
            """).fetchall()
    assert len(tied) == 2 and tied[0]["updated_at"] == tied[1]["updated_at"]
    for index, item in enumerate(tied, 1):
        page = client.get(workspace_url, params={"size": 1, "page": index}).json()
        assert page["items"][0]["root_id"] == item["root_id"] and page["total"] == 3
    matching = client.get(workspace_url, params={"search": "качеству", "kind": "point", "page": 20, "size": 1}).json()
    assert matching["total"] == 1 and matching["items"][0]["root_id"] == root_id and matching["page"] == 1
    assert matching["items"][0]["target_count"] == 2
    groups = client.get(root_url + "/groups").json()["items"]
    assert {group["kind"]: group["active_version_id"] for group in groups} == {"source": edited_id, "niche": niche, "point": latest}
    history = client.get(root_url + "/history", params={"kind": "point", "key": "hh:430"}).json()["items"]
    assert [item["version_id"] for item in history] == [latest, first]
    assert all(item["input_version_id"] == source_id for item in history)

    latest_url = f"{workspace_url}/versions/{latest}"
    assert client.put(latest_url + "/archive", json={"archived": True}).is_success
    assert client.put(root_url + "/archive", json={"archived": True}).is_success
    assert client.put(root_url + "/archive", json={"archived": False}).is_success
    archive = client.get(workspace_url, params={"archived": True}).json()["items"]
    assert len(archive) == 1 and archive[0]["archived_count"] == 1 and not archive[0]["root_archived"]
    groups = client.get(root_url + "/groups").json()["items"]
    assert next(group for group in groups if group["kind"] == "point")["active_version_id"] == first
    deleted = client.request("DELETE", latest_url, json={"confirmed": True})
    assert deleted.status_code == 409 and {"reason": "Публикации"} in deleted.json()["details"], deleted.text
    assert client.get(f"/api/versions/{latest}").is_success
    with db.connection() as conn:
        assert conn.execute("SELECT count(*) AS total FROM hh_publications WHERE version_id=%s", (latest,)).fetchone()["total"] == 1


def test_workspace_removes_free_source_and_preserves_shared_import(db, import_flow, contracts):
    client, _, _, _ = import_flow
    draft = completed_draft(import_flow, contracts[1])
    human_review(client, draft, "pass")
    source_id = draft["draft_id"]
    confirmed = read_draft(client, source_id)
    assert acceptance(client, confirmed).is_success

    root_id = draft["document"]["resume_id"]
    workspace = "/api/resume-workspace"
    root_url = f"{workspace}/resumes/{root_id}"
    for confirmation in (False, 1):
        assert client.request("DELETE", root_url, json={"confirmed": confirmation}).status_code == 422
    last_version = client.request("DELETE", f"{workspace}/versions/{source_id}", json={"confirmed": True})
    assert last_version.status_code == 409 and "Последняя исходная версия" in last_version.text

    assert client.request("DELETE", root_url, json={"confirmed": True}).is_success
    assert client.request("DELETE", root_url, json={"confirmed": True}).status_code == 404
    assert client.get(f"/api/versions/{source_id}").status_code == 404
    assert client.get(f"/api/resume-imports/{draft['source_artifact_id']}").is_success
    assert acceptance(client, confirmed).status_code == 404
    assert client.get(f"/api/resume-imports/drafts/{source_id}").status_code == 404


def test_workspace_delete_serializes_with_nested_snapshot_reference(db, import_flow, contracts):
    client, _, _, _ = import_flow
    draft = completed_draft(import_flow, contracts[1])
    human_review(client, draft, "pass")
    source_id = draft["draft_id"]
    assert acceptance(client, read_draft(client, source_id)).is_success
    root_id = draft["document"]["resume_id"]
    delete_url = f"/api/resume-workspace/resumes/{root_id}"

    def save_reference(conn, operation_id):
        conn.execute("""
            INSERT INTO run_snapshots(snapshot_id,operation_id,body,checksum,actor,reason)
            VALUES (%s,%s,%s,%s,'fixture','Ссылка на версию')
            """, (new_id(), operation_id, Jsonb({"context": {"versions": [source_id]}}), "0" * 64))

    with ThreadPoolExecutor(max_workers=1) as pool:
        with db.connection(write=True) as writer:
            save_reference(writer, new_id())
            pending = pool.submit(client.request, "DELETE", delete_url, json={"confirmed": True})
        rejected = pending.result(timeout=10)

    assert rejected.status_code == 409 and {"reason": "Операции и снимки"} in rejected.json()["details"]
    assert client.get(f"/api/versions/{source_id}").is_success
