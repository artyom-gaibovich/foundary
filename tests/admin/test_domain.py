"""Контрактные границы и независимая проверка потерь в legacy-проекции."""

import copy
from dataclasses import FrozenInstanceError
import json
from uuid import uuid4
import pytest
from foundary.common import ApplicationError, Audit, checksum
from foundary.resumes.domain.intake import parse_resume
from foundary.resumes.domain.validation import validate_definition, validate_document
from foundary.resumes.domain.version import create_version
from foundary.files.domain.artifact import create_file
from foundary.files.infrastructure.local import read_verified
from foundary.runs.domain.model_result import parse_payload
from foundary.runs.domain.snapshot import create_snapshot
from foundary.storage.legacy import CATALOG, analyze, source_key
from foundary.storage.legacy_resume import build_document, legacy_definition, verify_projection, resume_group


def test_it_and_teacher_contract_roundtrip(contracts):
    for definition, doc in contracts:
        version = create_version(doc, definition, Audit("test", "Проверка профессиональных разделов"))
        assert json.loads(version.document_json) == doc
        assert version.checksum == checksum(doc)
        with pytest.raises(FrozenInstanceError):
            version.version_id = str(uuid4())
        with pytest.raises(ApplicationError, match="не принадлежит"):
            create_version(doc, definition, Audit("test", "Изменение"), str(uuid4()), (str(uuid4()), str(uuid4())))


def test_wrong_grammar_kind_and_broken_links(contracts):
    definition, doc = contracts[0]
    with pytest.raises(ApplicationError) as error:
        validate_definition(doc)
    assert error.value.code == "STRUCTURE_INVALID"
    with pytest.raises(ApplicationError) as error:
        validate_document(definition, definition)
    assert error.value.code == "DOCUMENT_INVALID"
    doc["entities"][1]["values"]["projects"].append("missing")
    with pytest.raises(ApplicationError) as error:
        validate_document(definition, doc)
    assert error.value.code == "DOCUMENT_INVALID"
    assert error.value.details == ({"path": "entities.1.values.projects.1", "reason": "Связанная запись отсутствует."},)


def test_resume_citation_keeps_original_span_when_model_collapses_whitespace(contracts):
    definition, original = contracts[1]
    text = "Преподаватель\nНина\n\tИванова"
    values = {"name": "Нина Иванова"}
    citation = {"entity_id": "person", "field": "name", "quote": values["name"]}
    payload = {
        "document": {"sections": {"personal": ["person"]}, "entities": [
            {"id": "person", "type": "person", "values": values},
        ]},
        "sources": [citation], "questions": [],
    }

    parsed = parse_resume(payload, definition, str(uuid4()), original, text)
    citation_span = parsed.document["sources"][0]["locator"].split(";")[0]
    _, start, end = citation_span.split(":")
    assert text[int(start):int(end)] == "Нина\n\tИванова"

    citation["quote"] = values["name"] = "Нина Петрова"
    with pytest.raises(ApplicationError) as error:
        parse_resume(payload, definition, str(uuid4()), original, text)
    assert error.value.code == "EXECUTOR_RESPONSE_INVALID"


def test_resume_parse_keeps_grounded_facts_and_marks_unconfirmed_values(contracts):
    definition, original = contracts[1]
    payload = {
        "document": {"sections": {"personal": ["person"]}, "entities": [
            {"id": "person", "type": "person", "values": {"name": "Нина", "role": "Эксперт"}},
        ]},
        "sources": [
            {"entity_id": "person", "field": "name", "quote": "Нина"},
            {"entity_id": "person", "field": "role", "quote": "Эксперт университетского уровня"},
        ],
        "questions": [],
    }
    parsed = parse_resume(payload, definition, str(uuid4()), original, "Нина\nПреподаватель")
    assert parsed.document["entities"][0]["values"] == {"name": "Нина"}
    assert len(parsed.document["sources"]) == 1
    assert parsed.questions

    payload["sources"][1]["quote"] = "Преподаватель"
    with pytest.raises(ApplicationError) as error:
        parse_resume(payload, definition, str(uuid4()), original, "Нина\nПреподаватель")
    assert error.value.code == "EXECUTOR_RESPONSE_INVALID"
    assert error.value.details == ({"resume_parse_failure": "evidence"},)


def test_resume_markdown_citations_keep_literal_span_after_unescaping(contracts):
    definition, original = contracts[1]
    source = "name\\: Нина\nrole\\: Преподаватель \\(математика\\)"
    values = {"name": "Нина", "role": "Преподаватель (математика)"}
    payload = {"document": {"sections": {"personal": ["person"]}, "entities": [
        {"id": "person", "type": "person", "values": values},
    ]}, "sources": [{"entity_id": "person", "field": key, "quote": f"{key}: {value}"}
                    for key, value in values.items()], "questions": []}
    provenance = {**original, "file_format": "md"}
    parsed = parse_resume(payload, definition, str(uuid4()), provenance, source)
    assert parsed.document["entities"][0]["values"] == values
    spans = [item["locator"].split(";")[0].split(":")[1:] for item in parsed.document["sources"]]
    assert [source[int(start):int(end)] for start, end in spans] == source.splitlines()

    with pytest.raises(ApplicationError):
        parse_resume(payload, definition, str(uuid4()), {**original, "file_format": "txt"}, source)
    values["role"] = "Директор школы"
    with pytest.raises(ApplicationError):
        parse_resume(payload, definition, str(uuid4()), provenance, source)


def test_resume_text_can_be_supported_by_adjacent_quotes_only(contracts):
    definition, original = contracts[1]
    paragraphs = ["Преподаватель математики.", "Автор курса."]
    payload = {"document": {"sections": {"personal": ["person"]}, "entities": [
        {"id": "person", "type": "person", "values": {"name": "Нина", "role": "\n".join(paragraphs)}},
    ]}, "sources": [{"entity_id": "person", "field": "name", "quote": "Нина"},
                    *[{"entity_id": "person", "field": "role", "quote": text} for text in paragraphs]], "questions": []}
    result = parse_resume(payload, definition, str(uuid4()), original, "Нина\n" + "\n\n".join(paragraphs))
    assert result.document["entities"][0]["values"]["role"] == "\n".join(paragraphs)
    with pytest.raises(ApplicationError):
        parse_resume(payload, definition, str(uuid4()), original, "Нина\n" + "\nДругой текст.\n".join(paragraphs))


@pytest.mark.parametrize("raw", ["{", '{"document":{}}'])
def test_resume_parse_reports_invalid_output_format(raw):
    with pytest.raises(ApplicationError) as error:
        parse_payload(raw, "resume_parse")
    assert error.value.code == "RESUME_PARSE_FORMAT_INVALID"


@pytest.mark.parametrize(("month", "expected"), [
    ("Декабрь 2024", "2024-12"),
    ("12.2024", "2024-12"),
    ("2024-12", "2024-12"),
    ("по настоящее время", "present"),
    ("2024", None),
])
def test_resume_parse_normalizes_months_supported_by_source(contracts, month, expected):
    definition, original = contracts[0]
    payload = {
        "document": {"sections": {"experience": ["job"]}, "entities": [
            {"id": "job", "type": "job", "values": {"company": "Компания", "end": month}},
        ]},
        "sources": [
            {"entity_id": "job", "field": "company", "quote": "Компания"},
            {"entity_id": "job", "field": "end", "quote": month},
        ],
        "questions": [],
    }
    draft = parse_resume(payload, definition, str(uuid4()), original, "Компания\n" + month)
    assert draft.document["entities"][0]["values"].get("end") == expected
    assert bool(draft.questions) == (expected is None)


def test_file_missing_corrupt_and_symlink(tmp_path):
    content = "Сохранённый исходник".encode()
    artifact = create_file(content, "../../исходник.md", "text/markdown", '{"kind":"operator_upload"}')
    path = tmp_path / artifact.relative_path
    meta = {"relative_path": artifact.relative_path, "checksum": artifact.checksum, "byte_size": artifact.byte_size}
    with pytest.raises(ApplicationError) as error:
        read_verified(tmp_path, meta)
    assert error.value.code == "FILE_UNAVAILABLE"
    path.write_bytes(content)
    assert read_verified(tmp_path, meta) == content
    path.write_bytes(b"changed")
    with pytest.raises(ApplicationError) as error:
        read_verified(tmp_path, meta)
    assert error.value.code == "FILE_CHECKSUM_MISMATCH"
    path.unlink()
    path.symlink_to(tmp_path / "other")
    with pytest.raises(ApplicationError) as error:
        read_verified(tmp_path, meta)
    assert error.value.code == "FILE_PATH_INVALID"


def snapshot_body(definition, doc):
    return {"format_version":"1.0", "operation_kind":"adaptation", "generated_at":"2026-11-19T00:00:00Z", "source_document":doc, "source_files":[], "definition":definition, "effective_rules":[{"statement":"Факты сохраняются"}], "profile":{"key":"balance"}, "policy":"honest", "demand":{"vacancies":[{"title":"Синтетическая вакансия"}]}, "executor":{"kind":"provider", "adapter_type":"openai_compatible_chat", "connection_id":str(uuid4()), "model":"synthetic-test", "parameters":{}}, "response_schema_version":"1.0"}


def test_snapshot_has_no_credentials_and_no_late_artifacts(contracts):
    definition, doc = contracts[0]
    body = snapshot_body(definition, doc)
    saved = create_snapshot(str(uuid4()), str(uuid4()), body, "test", "Запуск")
    body["effective_rules"][0]["statement"] = "Новая настройка"
    assert json.loads(saved.body_json)["effective_rules"][0]["statement"] == "Факты сохраняются"
    body["executor"]["api_key"] = "test-secret"
    with pytest.raises(ApplicationError):
        create_snapshot(str(uuid4()), str(uuid4()), body, "test", "Запуск")


@pytest.mark.parametrize("endpoint", [123, "http://[broken", "file:///tmp/secret", "http://external.invalid", "https://example.invalid/?key=secret"])
def test_snapshot_rejects_invalid_endpoint_as_contract_error(contracts, endpoint):
    definition, doc = contracts[0]
    body = snapshot_body(definition, doc)
    body["executor"]["endpoint"] = endpoint
    with pytest.raises(ApplicationError) as error:
        create_snapshot(str(uuid4()), str(uuid4()), body, "test", "Проверка адреса")
    assert error.value.code == "EXECUTOR_CONFIG_INVALID"


def legacy_fixture():
    data = {table: [] for table in CATALOG}
    data["resume.candidate"] = [{"slug":"synthetic", "full_name":"Синтетический кандидат"}]
    head = {k: None for k in CATALOG["resume.resume"]["fields"]}
    head.update(id=1, candidate_slug="synthetic", version_label="Demo1", full_name="Синтетический кандидат", variant="base", target_role="Разработчик", about_summary="")
    data["resume.resume"] = [head]
    exp = {k: None for k in CATALOG["resume.experience"]["fields"]}
    exp.update(id=10,resume_id=1,company="Компания",ord=0, duration_months=0)
    data["resume.experience"] = [exp]
    project = {k: None for k in CATALOG["resume.project"]["fields"]}
    project.update(id=20,experience_id=10,name="Проект",ord=0)
    data["resume.project"] = [project]
    data["resume.project_achievement"] = [{"project_id":20,"text":"Сначала А", "position":0},{"project_id":20,"text":"Затем Б", "position":1}]
    return data


def test_legacy_independent_field_null_order_and_distinct_id_check():
    data = legacy_fixture()
    report, index, links = analyze(data)
    assert report["issues"] == [] and report["links"] == 5
    mapping = {key: str(uuid4()) for key in index}
    definition = legacy_definition(str(uuid4()), str(uuid4()))
    resume_id = str(uuid4())
    head = data["resume.resume"][0]
    document = build_document(head, data, mapping, definition, resume_id)
    assert document["resume_id"] != document["candidate_id"]
    assert verify_projection(head, data, mapping, definition, document, resume_id) == []
    broken = copy.deepcopy(document)
    broken["entities"][0]["values"].pop("about_summary")
    assert any(i["code"] == "projection_field_mismatch" for i in verify_projection(head, data, mapping, definition, broken, resume_id))
    broken = copy.deepcopy(document)
    project = next(e for e in broken["entities"] if e["type"] == "project")
    project["values"]["achievements"].reverse()
    assert verify_projection(head, data, mapping, definition, broken, resume_id)
    assert resume_group(head) != resume_group({**head, "target_role":"Преподаватель"})
