"""Корреляция, безопасные поля и публикация подтверждённых переходов."""

from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
import json
import logging
from types import SimpleNamespace
from uuid import UUID

from fastapi.testclient import TestClient
import pytest

from foundary.common import ApplicationError
from foundary.runtime.api import create_app
from foundary.runtime.bootstrap import build_provider_worker
from foundary.runtime_logging import LOGGER, current_correlation_id
from test_model_connections import AUDIT, KEY, api, launch, prepared, save, test_provider
from test_operation_execution import make_available


def events(caplog, **filters):
    return [
        current for record in caplog.records
        if (current := getattr(record, "runtime_event", None)) is not None
        and all(current.get(key) == value for key, value in filters.items())
    ]


def test_api_request_correlation_is_isolated_and_safe(caplog):
    secret = "fixture-secret-in-request-and-exception"
    caplog.set_level(logging.INFO, logger=LOGGER.name)

    def storage_status():
        assert current_correlation_id()
        raise RuntimeError(secret)

    services = SimpleNamespace(resume_import=SimpleNamespace(exports=None))
    app = create_app(services, readiness=lambda: None, storage_status=storage_status)

    def correlation(response, code):
        assert response.json()["code"] == code
        value = response.headers["X-Correlation-ID"]
        assert response.json()["correlation_id"] == str(UUID(value))
        return value

    with TestClient(app) as client:
        with ThreadPoolExecutor(2) as pool:
            failed, invalid = list(pool.map(lambda path: client.get(path, headers={"Authorization": secret}), [
                "/api/storage?token=" + secret, "/api/versions/" + secret,
            ]))
        first = correlation(failed, "STORAGE_UNAVAILABLE")
        second = correlation(invalid, "INPUT_INVALID")
        assert first != second
        assert client.get("/health/ready").is_success

    assert current_correlation_id() is None
    assert {current["route"] for current in events(caplog)} == {"/api/storage", "/api/versions/{version_id}"}
    assert [(current["http_status"], current["level"]) for current in events(caplog, correlation_id=first)] == [
        (503, "ERROR"),
    ]
    assert secret not in json.dumps(events(caplog))


def test_provider_retries_keep_correlation_and_safe_http_status(api, db, test_provider, caplog, monkeypatch):
    client, _, _ = api
    caplog.set_level(logging.INFO, logger=LOGGER.name)
    connection = save(client, "Ограничение запросов", "fixture", test_provider.endpoint, key=KEY)
    operation = prepared(client, connection)
    operation_id = operation["operation_id"]
    response = launch(client, operation)
    assert response.status_code == 201, response.text
    correlation_id = response.headers["X-Correlation-ID"]

    test_provider.mode["fixture"] = 429
    worker = build_provider_worker(db, "runtime-log-worker")
    for _ in range(3):
        make_available(db, operation_id)
        assert worker.run_one()

    timeline = events(caplog, correlation_id=correlation_id)
    provider = events(caplog, correlation_id=correlation_id, event="provider.request.completed", http_status=429)
    assert [current["attempt_number"] for current in provider] == [1, 2, 3]
    assert len({current["attempt_id"] for current in provider}) == 3
    assert all(current["http_status"] == 429 and current["stage"] == "cover_letter" for current in provider)
    assert all(current["run_id"] == operation["snapshot_id"] and current["operation_id"] == operation_id
               for current in provider)
    assert len(events(caplog, correlation_id=correlation_id, event="operation.retry.scheduled")) == 2
    assert events(caplog, correlation_id=correlation_id, event="operation.completed")[0]["outcome"] == "failed"
    assert KEY not in json.dumps(timeline)
    assert "lease_token" not in json.dumps(timeline)

    original_connection = db.connection

    @contextmanager
    def roll_back_write(**kwargs):
        with original_connection(**kwargs) as conn:
            yield conn
            if kwargs.get("write"):
                raise ApplicationError("TEST_ROLLBACK", "Проверка отката.", 409)

    with monkeypatch.context() as patch:
        patch.setattr(db, "connection", roll_back_write)
        failed_retry = client.post(f"/api/operations/{operation_id}/retry", json=AUDIT)
    assert failed_retry.json()["code"] == "TEST_ROLLBACK"
    assert not events(caplog, request_correlation_id=failed_retry.headers["X-Correlation-ID"])

    # До миграции у операции нет сохранённого идентификатора корреляции.
    with db.connection(write=True) as conn:
        conn.execute("UPDATE run_operations SET correlation_id=NULL WHERE operation_id=%s", (operation_id,))
    retry = client.post(f"/api/operations/{operation_id}/retry", json=AUDIT)
    assert retry.is_success, retry.text
    (queued,) = events(caplog, request_correlation_id=retry.headers["X-Correlation-ID"], event="operation.queued")
    assert queued["correlation_id"] == operation_id
    assert worker.run_one()
    (legacy_call,) = events(caplog, correlation_id=operation_id, event="provider.request.completed")
    assert legacy_call["attempt_number"] == 4
