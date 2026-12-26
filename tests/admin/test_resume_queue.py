"""Изолированные проверки планировщика и контрольных точек сбора резюме."""

from contextlib import nullcontext
from dataclasses import replace
from datetime import time, timedelta, timezone
from unittest.mock import ANY, Mock, call

import pytest
from fastapi.testclient import TestClient

from foundary.common import ApplicationError, new_id
from foundary.demand.application.resume_worker import ResumeWorker
from foundary.demand.infrastructure.collection_store import PostgresCollectionStore
from foundary.demand.infrastructure.resume_catalog import ResumeCatalog
from foundary.demand.infrastructure.resume_queue import ResumeQueue
from foundary.runtime import resume_collection_api
from foundary.runtime.api import create_app
from foundary.runtime.bootstrap import build_services


SETTINGS = {"query": "Node.js", "period_days": 7, "work_format": ["REMOTE"]}
PREFIX = "/api/resume-collection"


@pytest.fixture
def source():
    mock = Mock()
    mock.counts = (24, 3)
    mock.session.side_effect = lambda: nullcontext(mock)
    mock.preview.return_value = {"total": 24, "available": 3}
    mock.search.return_value = ["a", "a", "b", "c"]
    return mock


def test_resume_jobs_api_and_account(db, tmp_path, source):
    services = replace(build_services(db, tmp_path), resume_source=source)
    api = TestClient(create_app(services, readiness=lambda: None, storage_status=lambda: {}))
    account = PREFIX + "/account"
    assert api.get(account).json() == {"verified": False}
    assert api.put(account, json={"verified": "false"}).status_code == 422
    assert api.put(account, json={"verified": True}).json() == {"verified": True}
    assert ResumeQueue(db).verified()
    assert api.post(PREFIX + "/preview", json=SETTINGS).json() == source.preview.return_value
    assert api.post(PREFIX + "/preview", json={"age": 24}).status_code == 422
    assert api.get(PREFIX + "/runs").json() == {"runs": []}
    body = {"name": "Разработчики", "settings": SETTINGS}
    assert api.post(PREFIX + "/jobs", json=body | {"timezone": "Wrong"}).status_code == 422
    job = api.post(PREFIX + "/jobs", json=body).json()
    assert not job["enabled"] and job["next_at"] is None
    path = PREFIX + "/jobs/" + job["job_id"]
    queued = api.post(path + "/run")
    assert queued.status_code == 202
    run = PREFIX + "/runs/" + queued.json()["run_id"]
    assert api.post(path + "/run").status_code == 409
    assert api.post(run + "/retry").status_code == 409
    assert api.post(run + "/stop").json()["state"] == "stopped"
    assert api.post(run + "/stop").status_code == 409
    assert api.post(PREFIX + "/runs/" + new_id() + "/stop").status_code == 404
    edit = body | {"revision": job["revision"], "settings": {"query": "Python"}, "enabled": True}
    assert api.put(path, json=edit).json()["next_at"]
    assert api.put(path, json=edit).status_code == 409
    assert api.post(run + "/retry").status_code == 202
    detail = api.get(run).json()
    assert detail["state"] == "queued" and detail["settings"]["query"] == "Node.js"
    assert detail["correlation_id"] == queued.headers["X-Correlation-ID"]
    assert api.get(PREFIX + "/jobs").json()["jobs"][0]["last_state"] == "queued"
    assert api.post(PREFIX + "/runs", json=SETTINGS).status_code == 202
    assert api.get(PREFIX + "/runs?limit=1&offset=1").json()["runs"][0]["run_id"] == detail["run_id"]


def test_resume_preview_is_serial_and_releases_lock_after_error(db, tmp_path, source, monkeypatch):
    services = replace(build_services(db, tmp_path), resume_source=source)
    api = TestClient(create_app(services, readiness=lambda: None, storage_status=lambda: {}))
    monkeypatch.setattr(resume_collection_api, "PREVIEW_WAIT_SECONDS", 0)
    with resume_collection_api.PREVIEW_LOCK:
        busy = api.post(PREFIX + "/preview", json=SETTINGS)
        assert busy.status_code == 503 and busy.json()["code"] == "RESUME_PREVIEW_BUSY"
        source.session.assert_not_called()
    source.preview.side_effect = [ApplicationError("HH_NETWORK", "Ошибка сети.", 503), source.preview.return_value]
    assert api.post(PREFIX + "/preview", json=SETTINGS).json()["code"] == "HH_NETWORK"
    assert api.post(PREFIX + "/preview", json=SETTINGS).json() == source.preview.return_value


def test_resume_scheduler_isolated_and_recovers(db):
    queue = ResumeQueue(db)
    vacancies = PostgresCollectionStore(db)
    job = queue.save_job("Node", SETTINGS, time(9), "Europe/Moscow", True)
    run_id = queue.enqueue(job_id=job["job_id"])["run_id"]
    assert queue.jobs()[0]["next_at"] == job["next_at"]
    late = job["next_at"] + timedelta(days=5)
    with vacancies.worker_lock() as vacancy_lock, queue.worker_lock() as acquired:
        assert vacancy_lock and acquired and vacancies.claim(now=late) is None
        with ResumeQueue(db).worker_lock() as second:
            assert not second
        assert queue.claim(now=late)["run_id"] == run_id
        assert len(queue.runs()) == 1
        assert queue.jobs()[0]["next_at"] > late
    queue.enqueue(settings=SETTINGS)
    with queue.worker_lock():
        resumed = queue.claim(now=late)
        assert resumed["run_id"] == run_id and resumed["attempts"] == 2
        queue.finish(run_id)
        queue.finish(queue.claim(now=late)["run_id"])
        scheduled = queue.claim(now=late + timedelta(days=4))
        assert scheduled["trigger"] == "scheduled" and scheduled["settings"] == SETTINGS
        queue.finish(scheduled["run_id"])
        assert queue.claim(now=late + timedelta(days=4)) is None


def test_daily_limit_pauses_account_and_resumes_after_midnight(db, source):
    queue = ResumeQueue(db)
    run_id = queue.enqueue(settings=SETTINGS)["run_id"]
    source.card.side_effect = [
        {"title": "Первая"}, ApplicationError("HH_RESUME_DAILY_LIMIT", "Лимит", 429),
        {"title": "Вторая"}, {"title": "Третья"},
    ]
    catalog = Mock()
    catalog.save.return_value = "new"
    worker = ResumeWorker(queue, source, catalog)
    assert worker.run_one()
    paused = queue.run(run_id)
    assert paused["state"] == "queued" and paused["new"] == 1
    until = paused["resume_at"]
    assert until.astimezone(timezone(timedelta(hours=3))).time() == time(0)
    other = queue.enqueue(settings=SETTINGS)["run_id"]
    restarted = ResumeQueue(db)
    assert restarted.claim(now=until - timedelta(seconds=1)) is None
    assert restarted.run(other)["resume_at"] == until
    restarted.stop(other)
    with restarted.worker_lock():
        resumed = restarted.claim(now=until)
        assert resumed["run_id"] == run_id and resumed["attempts"] == 2
        worker._run(resumed)
    result = restarted.run(run_id)
    assert result["state"] == "succeeded" and result["new"] == 3 and result["resume_at"] is None
    source.search.assert_called_once()
    assert source.card.call_args_list == [call("a"), call("b"), call("b"), call("c")]


def test_resume_retry_keeps_progress(db, source):
    queue = ResumeQueue(db)
    run_id = queue.enqueue(settings=SETTINGS)["run_id"]
    source.card.side_effect = [
        {"title": "Разработчик"}, ApplicationError("HH_RESUME_UNAVAILABLE", "Недоступно."),
        ApplicationError("HH_COLLECTION_NETWORK", "Ошибка сети."), {"title": "Инженер"},
    ]
    catalog = Mock()
    catalog.save.side_effect = ["new", "updated"]
    worker = ResumeWorker(queue, source, catalog)
    assert worker.run_one()
    failed = queue.run(run_id)
    assert failed["state"] == "failed" and failed["error_message"] == "Ошибка сети."
    assert failed["new"] == 1 and failed["found"] == 3 and failed["unavailable"] == 1
    queue.retry(run_id)
    assert worker.run_one()
    result = queue.runs()[0]
    assert result["state"] == "succeeded" and result["attempts"] == 2 and not result["error_message"]
    assert result["new"] == result["updated"] == result["unavailable"] == 1
    assert result["unchanged"] == 0
    source.search.assert_called_once()
    catalog.unavailable.assert_called_once_with(ANY, run_id, "b")
    assert source.card.call_args_list == [call("a"), call("b"), call("c"), call("c")]
    with pytest.raises(ApplicationError, match="Повтор"):
        queue.retry(run_id)


@pytest.mark.parametrize("during", ["search", "card"])
def test_resume_stop_and_immediate_retry(db, source, during):
    queue = ResumeQueue(db)
    operator = ResumeQueue(db)
    run_id = queue.enqueue(settings=SETTINGS)["run_id"]

    def search(settings, stopped):
        assert not stopped()
        if during == "search":
            operator.stop(run_id)
            assert stopped()
            operator.retry(run_id)
            return ["a"]
        return ["a", "b"]

    def card(hh_id):
        if hh_id == "b":
            operator.stop(run_id)
            operator.retry(run_id)
        return {"title": "Разработчик"}

    source.search.side_effect = search
    source.card.side_effect = card
    catalog = Mock()
    catalog.save.return_value = "unchanged"
    worker = ResumeWorker(queue, source, catalog)
    assert worker.run_one()
    run = queue.run(run_id)
    assert run["state"] == "queued"
    assert run["found"] == (None if during == "search" else 2)
    assert run["unchanged"] == (0 if during == "search" else 1)
    source.search.side_effect = None
    source.search.return_value = ["a", "b"]
    source.card.side_effect = None
    source.card.return_value = {"title": "Разработчик"}
    assert worker.run_one()
    assert queue.run(run_id)["unchanged"] == 2
    assert catalog.save.call_count == 2
    assert not worker.run_one()


def test_resume_card_and_link_roll_back_together(db, source):
    queue = ResumeQueue(db)
    run_id = queue.enqueue(settings=SETTINGS)["run_id"]

    def failing_save(conn, *args):
        conn.execute("UPDATE resume_collection_account SET verified = true")
        # Ограничение столбца change сработает после записи в каталог.
        return "PRIVATE"

    catalog = Mock()
    catalog.save.side_effect = failing_save
    assert ResumeWorker(queue, source, catalog).run_one()
    result = queue.run(run_id)
    assert result["state"] == "failed" and "PRIVATE" not in result["error_message"]
    assert not queue.stored_ids(run_id) and not queue.verified()


def test_resume_write_barrier_after_claim(db):
    queue = ResumeQueue(db)
    run_id = queue.enqueue(settings=SETTINGS)["run_id"]
    with queue.worker_lock() as acquired:
        assert acquired and queue.claim()["run_id"] == run_id
        with db.connection() as conn:
            conn.execute("UPDATE admin_runtime SET backend = 'pending'")
        with pytest.raises(ApplicationError) as error:
            queue.search_result(run_id, ["a"])
        assert error.value.code == "STORAGE_NOT_ACTIVATED"
        assert queue.run(run_id)["found"] is None
    with pytest.raises(ApplicationError):
        queue.set_verified(True)
    assert not queue.verified()


def test_resume_empty_search_is_complete(db, source):
    queue = ResumeQueue(db)
    run_id = queue.enqueue(settings=SETTINGS)["run_id"]
    source.search.return_value = []
    assert ResumeWorker(queue, source, Mock()).run_one()
    detail = queue.run(run_id)
    assert detail["state"] == "succeeded" and detail["found"] == detail["unavailable"] == 0
    source.card.assert_not_called()


def test_resume_queue_and_catalog_share_results(db, source):
    queue, catalog = ResumeQueue(db), ResumeCatalog(db)
    worker = ResumeWorker(queue, source, catalog)
    job = queue.save_job("Node", SETTINGS, time(9), "Europe/Moscow", False)
    first = queue.enqueue(job_id=job["job_id"])["run_id"]
    card = {"resume": {"title": "Разработчик"}, "complete": True}
    source.card.return_value = card
    assert worker.run_one()
    assert queue.run(first)["new"] == 3
    assert catalog.search({"run_id": first}, None, "collected", 10, 0)["total"] == 3
    second = queue.enqueue(job_id=job["job_id"])["run_id"]
    source.card.side_effect = [
        card, {"resume": {"title": "Ведущий разработчик"}, "complete": True},
        ApplicationError("HH_RESUME_UNAVAILABLE", "Недоступно."),
    ]
    assert worker.run_one()
    result = queue.run(second)
    assert result["unchanged"] == result["updated"] == result["unavailable"] == 1
    assert catalog.search({"run_id": second}, None, "collected", 10, 0)["total"] == 2
    assert catalog.search({"job_id": job["job_id"]}, None, "collected", 10, 0)["total"] == 3
    assert catalog.detail("c")["available"] is False
