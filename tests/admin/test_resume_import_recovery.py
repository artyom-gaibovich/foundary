"""Исправление неподтверждённого описания проекта в той же попытке разбора."""

from copy import deepcopy
import json
import logging

import pytest

from foundary.common import canonical, new_id
from foundary.resumes.domain.parse_dates import add_current_job_end
from foundary.runs.application.model_context import model_prompt, model_result
from foundary.runs.infrastructure.model_provider import OpenAIChatProvider
from foundary.runs.infrastructure.worker import StageWorker
from foundary.runtime.bootstrap import build_provider_worker
from foundary.runtime_logging import LOGGER
from test_model_connections import TestRunnerTransport, api, check, save, test_provider
from test_resume_import import prepared_structure, start_parse, upload


@pytest.mark.parametrize("text", (
    "Февраль 2021 — Март 2024\nТекущий проект по настоящее время",
    "Февраль 2021 — Март 2024\nФевраль 2021 — по настоящее время",
))
def test_missing_end_requires_an_unambiguous_date_range(contracts, text):
    payload = {
        "document": {"entities": [{"id": "job", "type": "job", "values": {"start": "2021-02"}}]},
        "sources": [{"entity_id": "job", "field": "start", "quote": "Февраль 2021"}],
    }
    assert not add_current_job_end(payload, contracts[0][0], text)
    assert "end" not in payload["document"]["entities"][0]["values"]


@pytest.mark.parametrize("adapter", ("codex", "provider"))
@pytest.mark.parametrize("corrected", (False, True))
def test_parse_evidence_recovery_keeps_attempt_and_records_reason(
    adapter, corrected, api, db, contracts, test_provider, monkeypatch, caplog,
):
    client, _, _ = api
    caplog.set_level(logging.INFO, logger=LOGGER.name)
    content = ("Февраль 2021 — по настоящее время\nООО Пример\nСервис\nПередача заявок в очередь.\n"
               "Другой работодатель\nФевраль 2021 — Март 2024")
    source = upload(client, content.encode()).json()
    definition = prepared_structure(client, contracts[0])
    bad = {
        "document": {"sections": {"experience": ["job"]}, "entities": [
            {"id": "job", "type": "job", "values": {
                "company": "ООО Пример", "start": "2021-02", "projects": ["project"],
            }},
            {"id": "project", "type": "project", "values": {"name": "Сервис", "description": "Автоматизация заявок."}},
        ]},
        "sources": [
            {"entity_id": "job", "field": "company", "quote": "ООО Пример"},
            {"entity_id": "job", "field": "start", "quote": "Февраль 2021"},
            {"entity_id": "project", "field": "name", "quote": "Сервис"},
            {"entity_id": "project", "field": "description", "quote": "Передача заявок в очередь."},
        ],
        "questions": [],
    }
    good = deepcopy(bad)
    good["document"]["entities"][1]["values"]["description"] = "Передача заявок в очередь."
    prompts = []

    def reply(prompt):
        prompts.append(json.loads(prompt))
        return canonical(good if corrected and len(prompts) == 2 else bad)

    if adapter == "codex":
        connection = save(client, "Исполнитель Codex", "test-codex")
        worker_id = new_id()
        runner = TestRunnerTransport(client, worker_id)
        runner.request("PUT", "/presence", {"state": "ready", "models": ["test-codex"]})

        class Executor:
            def execute(self, value, stop):
                return model_result(value, reply(model_prompt(value)))

        worker = StageWorker(runner, worker_id, {"resume_parse": Executor()})
    else:
        connection = save(client, "Языковая модель", "test-provider", test_provider.endpoint)
        assert check(client, connection)["ready"]
        monkeypatch.setattr(OpenAIChatProvider, "_request", lambda self, connection, system, prompt, timeout: reply(prompt))
        worker = build_provider_worker(db, "parse-test")

    launched = start_parse(client, source, definition, connection)
    assert launched.is_success, launched.text
    operation_id = launched.json()["operation_id"]
    assert worker.run_one()
    operation = client.get(f"/api/operations/{operation_id}").json()
    assert len(operation["attempts"]) == 1
    assert len(prompts) == 2
    assert "непрерывный фрагмент" in prompts[0]["input"]["instructions"]
    assert "неподтверждённые значения" in prompts[1]["input"]["validation_feedback"]
    if corrected:
        assert operation["status"] == "waiting_decision"
        draft = client.get(f"/api/resume-imports/drafts/{operation['resume_import']['draft_id']}").json()
        project = next(entity for entity in draft["document"]["entities"] if entity["type"] == "project")
        assert project["values"]["description"] == "Передача заявок в очередь."
        job = next(entity for entity in draft["document"]["entities"] if entity["type"] == "job")
        assert job["values"]["end"] == "present"
    else:
        code = "RESUME_PARSE_EVIDENCE_INVALID"
        assert operation["status"] == "failed"
        assert operation["attempts"][0]["error_code"] == code
        assert operation["resume_import"]["draft_id"] is None
        completion = next(record.runtime_event for record in caplog.records
                          if getattr(record, "runtime_event", {}).get("event") == "operation.attempt.completed")
        assert completion["operation_id"] == operation_id
        assert completion["error_code"] == code
        assert "Автоматизация заявок" not in json.dumps(completion, ensure_ascii=False)
