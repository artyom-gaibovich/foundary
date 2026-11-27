"""Сценарии FNDR-012 на PostgreSQL и независимый протокол с подменой провайдера."""

from dataclasses import asdict, replace
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from io import BytesIO
import json
import os
from threading import Event, Thread
from time import sleep

from fastapi.testclient import TestClient
import pytest

from foundary.common import canonical, new_id
from foundary.runs.application.executor import ExecuteStageInput, StageExecutionError
from foundary.runs.domain.connection import CODEX, PROVIDER
from foundary.runs.infrastructure.execution import PostgresStageQueue
from foundary.runs.infrastructure.model_provider import OpenAIChatProvider
from foundary.runs.infrastructure.connections import PostgresConnectionReader
from foundary.runs.infrastructure.vault import LocalCredentialVault
from foundary.runs.infrastructure.worker import StageWorker
from foundary.runtime.api import create_app
from foundary.runtime.bootstrap import build_provider_worker, build_services
from foundary.runtime.codex_runner import RunnerClient

AUDIT = {"actor": "local_operator", "reason": "Синтетическая проверка FNDR-012"}
TOKEN = "fixture-runner-token-" + "F" * 32
KEY = "synthetic-provider-key-change05"
COVER = {"text": "Тестовое сопроводительное письмо", "references": []}


class Provider:
    def __init__(self):
        self.calls = []
        self.mode = {}

    def handle(self):
        provider = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args):
                return

            def do_POST(self):
                body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                provider.calls.append((self.path, body, self.headers.get("Authorization")))
                status = provider.mode.get(body["model"], 200)
                if status == "timeout":
                    sleep(0.4)
                    status = 200
                probe = body["messages"][1]["content"] == "Ответь одним словом OK."
                content = "OK" if probe else canonical(COVER)
                if status == "bad_payload":
                    status, content = 200, '{"unknown":"wrong"}'
                if status == "bad_transport":
                    status, content = 200, None
                if status == "reflected_key":
                    status, content = 200, canonical({"text": KEY, "references": []})
                packet = {"choices": [{"message": {"content": content}}]} if status == 200 else {"detail": KEY}
                self.send_response(status)
                if status == 302:
                    self.send_header("Location", "/unexpected/chat/completions")
                self.end_headers()
                try:
                    self.wfile.write(canonical(packet).encode())
                except BrokenPipeError:
                    pass

        return Handler


@pytest.fixture
def test_provider():
    probe = Provider()
    with ThreadingHTTPServer(("127.0.0.1", 0), probe.handle()) as server:
        thread = Thread(target=server.serve_forever, daemon=True)
        thread.start()
        probe.endpoint = f"http://127.0.0.1:{server.server_port}/v1/chat/completions"
        yield probe
        server.shutdown()
        thread.join()


@pytest.fixture
def api(db, tmp_path, monkeypatch):
    master = tmp_path / "master.key"
    master.write_bytes(os.urandom(32))
    master.chmod(0o600)
    token = tmp_path / "runner.token"
    token.write_text(TOKEN)
    token.chmod(0o600)
    monkeypatch.setenv("FOUNDARY_MASTER_KEY_FILE", str(master))
    services = build_services(db, tmp_path)
    app = create_app(services, readiness=lambda: None, storage_status=lambda: {}, runner_token_file=token)
    with TestClient(app) as client:
        yield client, services, master


def save(client, name, model, endpoint=None, key=None, current=None, clear=False):
    body = {"name": name, "adapter_type": PROVIDER if endpoint else CODEX, "model": model, "endpoint": endpoint,
            "new_key": key, "clear_key": clear, "expected_revision": current["revision_id"] if current else None}
    if current:
        response = client.put(f"/api/connections/{current['connection_id']}", json=body)
    else:
        response = client.post("/api/connections", json=body)
    assert response.is_success, response.json()
    return response.json()


def check(client, connection):
    return client.post(f"/api/connections/{connection['connection_id']}/check").json()


def prepared(client, connection, kind="cover_letter"):
    snapshot = {
        "format_version": "1.0", "operation_kind": "synthetic_resume", "generated_at": "2026-11-20T00:00:00Z",
        "source_document": None, "source_files": [], "definition": {}, "effective_rules": [], "profile": None,
        "policy": None, "demand": None, "response_schema_version": "1.0",
    }
    body = {"operation_id": new_id(), "snapshot_id": new_id(), "operation_type": snapshot["operation_kind"],
            "request_id": new_id(), **AUDIT,
            "stages": [{"kind": kind, "title": "Синтетический этап", "input": {"case": "short"}, "review": "report"}]}
    response = client.post("/api/runs/snapshots", json={
        "snapshot_id": body["snapshot_id"], "operation_id": body["operation_id"], **AUDIT,
        "body": snapshot, "connection_id": connection["connection_id"],
    })
    assert response.status_code == 201, response.json()
    body["snapshot_hash"] = response.json()["checksum"]
    return body


def read(client, operation):
    return client.get(f"/api/operations/{operation['operation_id']}").json()


def launch(client, operation):
    return client.post("/api/operations", json=operation)


def test_provider_waits_for_slow_resume_parse(monkeypatch):
    connection = {"model": "fixture", "endpoint": "https://api.example.test/v1/chat/completions"}
    adapter = OpenAIChatProvider(None, None)
    monkeypatch.setattr(adapter, "credential_for", lambda _: None)
    snapshot = {"executor": connection, "source_document": None, "source_files": [], "definition": {},
                "effective_rules": [], "profile": None, "policy": None, "demand": None}
    value = ExecuteStageInput(
        operation_id="operation", stage_id="stage", attempt_id="attempt", fencing_counter=1,
        kind="resume_parse", input_hash="input", input_json="{}", snapshot_id="snapshot",
        snapshot_hash="snapshot-hash", snapshot_json=canonical(snapshot),
        dependency_results_json="[]", decisions_json="[]", deadline_seconds=300,
    )
    payload = {"document": {}, "sources": [], "questions": []}
    timeouts = []

    def respond(request, *, timeout):
        timeouts.append(timeout)
        prompt = json.loads(request.data)["messages"][1]["content"]
        probe = prompt == "Ответь одним словом OK."
        if prompt.startswith("{") and timeout < 145:
            raise TimeoutError
        content = "OK" if probe else canonical(payload)
        return BytesIO(canonical({"choices": [{"message": {"content": content}}]}).encode())

    monkeypatch.setattr(adapter.opener, "open", respond)
    assert json.loads(adapter.execute(value, Event()))["payload"] == payload
    with pytest.raises(StageExecutionError) as failure:
        adapter.execute(replace(value, deadline_seconds=40), Event())
    assert failure.value.code == "EXECUTOR_TIMEOUT"
    adapter.probe(connection)
    adapter.generate(connection, "Проверка", "Обычный запрос")
    assert timeouts == [300, 40, 12, 120]


def test_selection_keeps_frozen_model_and_credentials_are_write_only(api, db, test_provider, caplog):
    client, _, _ = api
    main = save(client, "Основной", "model-first", test_provider.endpoint, KEY)
    other = save(client, "Дополнительный", "model-other", test_provider.endpoint.replace("/v1/", "/v2/"), "fixture-second-secret")
    assert client.get("/api/connections").json()["connections"][0]["connection_id"] == other["connection_id"]
    assert main["credential"]["configured"] and main["credential"]["mask"] == "••••ge05"
    assert set(main["credential"]) == {"configured", "mask", "updated_at"}
    with db.connection() as conn:
        encrypted = conn.execute("SELECT nonce,ciphertext FROM model_credentials WHERE connection_id=%s",
                                 (main["connection_id"],)).fetchone()
    assert len(encrypted["nonce"]) == 12
    assert KEY.encode() not in encrypted["ciphertext"]

    assert check(client, main)["ready"]
    initial = prepared(client, main)
    assert launch(client, initial).status_code == 201
    refreshed = save(client, "Основной", "model-new", test_provider.endpoint, current=main)
    assert refreshed["credential"]["mask"] == main["credential"]["mask"]
    assert check(client, refreshed)["ready"]
    next_run = prepared(client, refreshed)
    assert launch(client, next_run).status_code == 201

    worker = build_provider_worker(db, "provider-test")
    assert worker.run_one() and worker.run_one()
    assert read(client, initial)["executor"]["model"] == "model-first"
    assert read(client, next_run)["executor"]["model"] == "model-new"
    assert read(client, next_run)["stages"][0]["result"]["payload"] == COVER
    requests = [(body, token) for _, body, token in test_provider.calls if body["messages"][1]["content"].startswith("{")]
    assert [body["model"] for body, _ in requests] == ["model-first", "model-new"]
    assert all(token == "Bearer " + KEY for _, token in requests)
    assert all([message["role"] for message in body["messages"]] == ["system", "user"] for body, _ in requests)
    assert all(KEY not in canonical(body) and "lease_token" not in canonical(body) for body, _ in requests)
    frozen = client.get("/api/runs/snapshots/" + initial["snapshot_id"]).json()
    assert KEY not in canonical(frozen) and "ciphertext" not in canonical(frozen)
    assert KEY not in client.get("/api/connections").text
    assert KEY not in client.get(f"/api/operations/{initial['operation_id']}").text
    assert KEY not in caplog.text

    changed = save(client, "Основной", "model-new", test_provider.endpoint, current=refreshed, clear=True)
    assert not changed["credential"]["configured"]
    assert launch(client, next_run).status_code == 201  # Идемпотентное чтение уже поставленной операции.
    delayed = prepared(client, refreshed)
    assert launch(client, delayed).is_success  # Новый снимок после очистки использует подключение без ключа.
    assert worker.run_one()
    assert test_provider.calls[-1][2] is None


def test_check_security_and_failures(api, db, test_provider):
    client, _, master = api
    for adapter, endpoint, code in (
        ("anthropic_native", None, "ADAPTER_UNSUPPORTED"),
        (PROVIDER, "https://api.example.test/v1", "PROVIDER_ADDRESS_INVALID"),
        (PROVIDER, "https://key@api.example.test/v1/chat/completions", "PROVIDER_ADDRESS_INVALID"),
        (PROVIDER, "https://api.example.test/v1/chat/completions?token=secret", "PROVIDER_ADDRESS_INVALID"),
        (PROVIDER, "http://api.example.test/v1/chat/completions", "PROVIDER_ADDRESS_INVALID"),
    ):
        response = client.post("/api/connections", json={"name": "Проверка", "adapter_type": adapter, "endpoint": endpoint, "model": "m1"})
        assert response.json()["code"] == code

    row = save(client, "Провайдер", "fixture", test_provider.endpoint, KEY)
    for mode, expected in ((401, "PROVIDER_UNAUTHORIZED"), (302, "PROVIDER_ADDRESS_INVALID"),
                           ("bad_transport", "EXECUTOR_RESPONSE_INVALID")):
        test_provider.mode["fixture"] = mode
        request_count = len(test_provider.calls)
        state = check(client, row)
        assert state["code"] == expected
        assert KEY not in canonical(state)
        assert len(test_provider.calls) == request_count + 1

    test_provider.mode["fixture"] = "timeout"
    adapter = OpenAIChatProvider(PostgresConnectionReader(db), LocalCredentialVault(master), timeout=0.05)
    with pytest.raises(Exception, match="отведённое время") as failure:
        adapter.probe(row)
    assert failure.value.code == "EXECUTOR_TIMEOUT"

    test_provider.mode["fixture"] = 200
    assert check(client, row)["ready"]
    for mode in ("bad_payload", "reflected_key"):
        run = prepared(client, row)
        assert launch(client, run).is_success
        test_provider.mode["fixture"] = mode
        assert build_provider_worker(db, "provider-test").run_one()
        assert read(client, run)["stages"][0]["error_code"] == "EXECUTOR_RESPONSE_INVALID"
        assert KEY not in canonical(read(client, run))
        test_provider.mode["fixture"] = 200

    old_master = master.read_bytes()
    master.write_bytes(os.urandom(32))
    assert check(client, row)["code"] == "CREDENTIAL_STORE_LOCKED"
    master.write_bytes(old_master)
    master.chmod(0o644)
    assert check(client, row)["code"] == "CREDENTIAL_STORE_LOCKED"


def test_old_address_and_removed_key_cannot_route_snapshot(api, db, test_provider):
    client, _, _ = api
    row = save(client, "Провайдер", "fixture", test_provider.endpoint, KEY)
    assert check(client, row)["ready"]
    queued = prepared(client, row)
    assert launch(client, queued).is_success
    changed = save(client, "Провайдер", "fixture", test_provider.endpoint.replace("/v1/", "/v2/"), "fixture-new-key", row)
    worker = build_provider_worker(db, "provider-test")
    assert worker.run_one()
    assert read(client, queued)["stages"][0]["error_code"] == "CREDENTIAL_ENDPOINT_CHANGED"

    assert check(client, changed)["ready"]
    queued = prepared(client, changed)
    assert launch(client, queued).is_success
    save(client, "Провайдер", "fixture", changed["endpoint"], current=changed, clear=True)
    assert worker.run_one()
    assert read(client, queued)["stages"][0]["error_code"] == "CREDENTIAL_REQUIRED"


class TestRunnerTransport(RunnerClient):
    __test__ = False

    def __init__(self, api, worker_id):
        self.api = api
        self.base = f"/api/runner/{worker_id}"

    def request(self, method, route, body=None):
        response = self.api.request(method, self.base + route, json=body, headers={"Authorization": "Bearer " + TOKEN})
        if not response.is_success:
            from foundary.common import ApplicationError
            error = response.json()
            raise ApplicationError(error["code"], error["message"], response.status_code)
        return response.json()


def test_runner_auth_routing_heartbeat_cancel_and_explicit_new_selection(api, db, test_provider):
    client, _, _ = api
    provider = save(client, "Провайдер", "fixture", test_provider.endpoint)
    codex = save(client, "Хост", "test-codex")
    run = prepared(client, codex)
    assert launch(client, run).json()["code"] == "RUNNER_OFFLINE"

    worker_id = new_id()
    runner = TestRunnerTransport(client, worker_id)
    assert client.post(runner.base + "/claim").status_code == 401
    runner.request("PUT", "/presence", {"state": "unauthorized", "models": ["test-codex"]})
    assert launch(client, run).json()["code"] == "RUNNER_UNAUTHORIZED"
    runner.request("PUT", "/presence", {"state": "ready", "models": ["different-model"]})
    assert launch(client, run).json()["code"] == "RUNNER_MODEL_UNSUPPORTED"
    runner.request("PUT", "/presence", {"state": "ready", "models": ["test-codex"]})
    not_supported = prepared(client, codex, "unknown-kind")
    assert launch(client, not_supported).json()["code"] == "STAGE_UNSUPPORTED"

    assert check(client, provider)["ready"]
    provider_run = prepared(client, provider)
    assert launch(client, provider_run).is_success
    assert runner.claim(worker_id, ("cover_letter",)) is None
    test_provider.mode["fixture"] = 401
    assert build_provider_worker(db, "provider-test").run_one()
    assert read(client, provider_run)["stages"][0]["error_code"] == "PROVIDER_UNAUTHORIZED"
    assert runner.claim(worker_id, ("cover_letter",)) is None

    assert launch(client, run).is_success
    assert not build_provider_worker(db, "provider-test").run_one()
    stopped = Event()
    processing = Event()

    class Cancellable:
        def execute(self, value, stop):
            assert "lease_token" not in canonical(asdict(value))
            processing.set()
            if stop.wait(5):
                stopped.set()
            return canonical({"kind": "cover_letter", "payload": COVER, "warnings": []})

    stage_worker = StageWorker(runner, worker_id, {"cover_letter": Cancellable()}, heartbeat_seconds=0.05)
    thread = Thread(target=stage_worker.run_one)
    thread.start()
    assert processing.wait(4)
    for _ in range(30):
        if read(client, run)["attempts"][0]["heartbeat_at"]:
            break
        sleep(0.03)
    assert read(client, run)["attempts"][0]["heartbeat_at"]
    assert client.post(f"/api/operations/{run['operation_id']}/cancel", json=AUDIT).is_success
    assert stopped.wait(4)
    thread.join(4)
    assert read(client, run)["status"] == "cancelled"
    assert not read(client, run)["stages"][0]["result"]

    second = prepared(client, codex)
    assert launch(client, second).is_success
    lease = runner.claim(worker_id, ("cover_letter",))
    assert lease.authority.operation_id == second["operation_id"]
    with pytest.raises(Exception) as wrong_role:
        PostgresStageQueue(db, adapter_type=PROVIDER).start(lease.authority)
    assert wrong_role.value.code == "ATTEMPT_STALE"
    runner.start(lease.authority)
    runner.complete(lease.authority, canonical({"kind": "cover_letter", "payload": COVER, "warnings": []}))
    assert read(client, second)["status"] == "waiting_decision"
    assert read(client, provider_run)["status"] == "failed"
