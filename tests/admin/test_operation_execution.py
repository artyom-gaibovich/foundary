"""Интеграционные сценарии FNDR-011 на отдельных PostgreSQL-базах."""

from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from datetime import timedelta
from http.client import HTTPConnection
from http.server import BaseHTTPRequestHandler, HTTPServer
import json
import multiprocessing
from threading import Barrier, Event, Thread
from time import monotonic, sleep

from fastapi.testclient import TestClient
from psycopg import OperationalError
import pytest

from foundary.common import ApplicationError, Audit, canonical, checksum, new_id
from foundary.resumes.application.accept import AcceptInput
from foundary.resumes.application.accept_result import AcceptResumeResultUseCase
from foundary.resumes.infrastructure.postgres import PostgresVersionReader, PostgresVersionWriter
from foundary.runs.application.acceptance import DeliverAcceptanceEventsUseCase
from foundary.runs.application.context import ReadContextInput, SaveSnapshotInput
from foundary.runs.application.execution import (
    DecideOperationInput, OperationActionInput, PrepareOperationInput, ReadOperationsInput,
)
from foundary.runs.domain.execution import Decision, StageDefinition
from foundary.runs.infrastructure.acceptance import PostgresAcceptanceOutbox
from foundary.runs.infrastructure.execution import PostgresStageQueue
from foundary.runs.infrastructure.worker import StageWorker
from foundary.runtime.api import create_app
from foundary.runtime.bootstrap import build_services
from foundary.settings.infrastructure.postgres import PostgresSettingsReader
from foundary.storage.postgres import Database

from test_domain import snapshot_body
from test_postgres import save_structure

AUDIT = Audit("local_operator", "Подтверждено в тестовом сценарии")
EXAMPLE_STAGE = "semantic_review"


class Operations:
    def __init__(self, db, files_root, contracts):
        self.db, self.files_root = db, files_root
        self.services = build_services(db, files_root)
        self.definition, self.document = contracts[0]
        save_structure(self.services, self.definition)
        self.services.accept_version.execute(AcceptInput(canonical(self.document), AUDIT.actor, AUDIT.reason))

    def prepare(self, *, stages=None):
        context = snapshot_body(self.definition, self.document)
        operation_id, snapshot_id = new_id(), new_id()
        saved = self.services.save_snapshot.execute(SaveSnapshotInput(
            snapshot_id, operation_id, canonical(context), AUDIT.actor, AUDIT.reason,
        ))
        value = PrepareOperationInput(operation_id, snapshot_id, saved.checksum, context["operation_kind"], new_id(),
                                      AUDIT.actor, AUDIT.reason, stages or (StageDefinition(EXAMPLE_STAGE, "Проверка", "{}", "report"),))
        assert self.services.prepare_operation.execute(value) == operation_id
        return value, context

    def read(self, operation_id, *, services=None):
        return json.loads((services or self.services).read_operations.execute(ReadOperationsInput(operation_id)))

    def cancel(self, operation_id):
        self.services.cancel_operation.execute(OperationActionInput(operation_id, AUDIT.actor, AUDIT.reason))

    def decision(self, operation_id, action):
        return Decision(decision_id=new_id(), action=action, audit=AUDIT, **self.read(operation_id)["decision_target"])

    def apply(self, operation_id, decision):
        self.services.decide_operation.execute(DecideOperationInput(operation_id, decision))


@pytest.fixture
def operations(db, tmp_path, contracts):
    return Operations(db, tmp_path, contracts)


def result(payload=None, kind=EXAMPLE_STAGE):
    return canonical({"kind": kind, "payload": payload if payload is not None else {"findings": []}, "warnings": []})


def claim_and_start(queue, worker="worker-1", kind=EXAMPLE_STAGE):
    lease = queue.claim(worker, (kind,))
    assert lease
    queue.start(lease.authority)
    return lease


def expect_code(code, action):
    with pytest.raises(ApplicationError) as error:
        action()
    assert error.value.code == code


def wait_until(test, seconds=5):
    deadline = monotonic() + seconds
    while not test():
        assert monotonic() < deadline, "Состояние не изменилось за отведённое время"
        sleep(0.02)


def count(db, table):
    with db.connection() as conn:
        return conn.execute(f"SELECT count(*) AS n FROM {table}").fetchone()["n"]


def make_available(db, operation_id):
    with db.connection() as conn:
        conn.execute("UPDATE run_stages SET available_at=clock_timestamp() WHERE operation_id=%s AND status='ready'", (operation_id,))


def test_racing_claim_heartbeat_and_expiry_before_and_after_reclaim(operations):
    value, _ = operations.prepare()
    queue = PostgresStageQueue(operations.db, lease=timedelta(seconds=0.4))
    barrier = Barrier(2)

    def compete(name):
        barrier.wait()
        return queue.claim(name, (EXAMPLE_STAGE,))

    with ThreadPoolExecutor(2) as pool:
        leases = list(pool.map(compete, ("worker-1", "worker-2")))
    (old,) = [lease for lease in leases if lease]
    first = operations.read(value.operation_id)["attempts"][0]
    assert first["status"] == "leased"
    queue.start(old.authority)
    sleep(0.02)
    assert queue.heartbeat(old.authority) is False
    first_with_heartbeat = operations.read(value.operation_id)["attempts"][0]
    assert first_with_heartbeat["heartbeat_at"]
    assert first_with_heartbeat["expires_at"] > first["expires_at"]
    expect_code("ATTEMPT_STALE", lambda: queue.heartbeat(replace(old.authority, lease_token=new_id())))

    def expired():
        with operations.db.connection() as conn:
            return conn.execute("SELECT expires_at<=clock_timestamp() AS expired FROM run_attempts WHERE attempt_id=%s",
                                (old.authority.attempt_id,)).fetchone()["expired"]

    wait_until(expired)
    expect_code("ATTEMPT_STALE", lambda: queue.complete(old.authority, result()))
    assert queue.recover_expired() == 1
    new = claim_and_start(queue, worker="worker-3")
    assert new.authority.fencing_counter == old.authority.fencing_counter + 1
    assert new.input_hash == old.input_hash
    expect_code("ATTEMPT_STALE", lambda: queue.complete(old.authority, result()))
    assert queue.complete(new.authority, result()) == new.authority.attempt_id
    assert queue.complete(new.authority, result()) == new.authority.attempt_id
    expect_code("RESULT_MISMATCH", lambda: queue.complete(new.authority, result({"changed": True})))
    detail = operations.read(value.operation_id)
    assert [attempt["status"] for attempt in detail["attempts"]] == ["expired", "succeeded"]
    assert detail["status"] == "waiting_decision"
    assert "lease_token" not in canonical(detail)
    assert count(operations.db, "run_results") == 1


def test_resume_decision_after_restart_dependencies_and_snapshot_isolation(operations):
    stages = (
        StageDefinition("resume_parse", "Подготовить разбор", '{"exact":"вход"}', "advance", True),
        StageDefinition(EXAMPLE_STAGE, "Проверить отчёт", "{}", "report"),
    )
    value, context = operations.prepare(stages=stages)
    op = value.operation_id
    assert operations.services.prepare_operation.execute(value) == op
    mismatch = replace(value, stages=(replace(stages[0], title="Изменено"), stages[1]))
    expect_code("REQUEST_MISMATCH", lambda: operations.services.prepare_operation.execute(mismatch))
    previous = operations.read(op)
    assert previous["status"] == "waiting_decision"
    assert previous["stages"][0]["input"] == {"exact": "вход"}

    fresh = build_services(Database(operations.db.dsn), operations.files_root)
    app = create_app(fresh, readiness=lambda: None, storage_status=lambda: {"backend": "postgres"})
    with TestClient(app) as client:
        assert client.get("/api/operations/" + op).json() == previous
        assert client.get("/api/operations").json()["operations"][0]["operation_id"] == op
        assert fresh.stage_queue.claim("worker", ("resume_parse",)) is None
        decision = operations.decision(op, "approve")
        stale = decision.body() | {"target_hash": "f" * 64}
        assert client.post(f"/api/operations/{op}/decisions", json=stale).json()["code"] == "PLAN_STALE"
        saved = client.post(f"/api/operations/{op}/decisions", json=decision.body())
        assert saved.json()["actions"] == ["cancel"]
        assert client.post(f"/api/operations/{op}/decisions", json=decision.body()).json() == saved.json()

    first = claim_and_start(fresh.stage_queue, kind="resume_parse")
    assert json.loads(first.decisions_json) == [decision.body()]
    stage_result = result({"parsed": True}, kind="resume_parse")
    fresh.stage_queue.complete(first.authority, stage_result)
    assert fresh.stage_queue.claim("worker", (EXAMPLE_STAGE,)) is None
    second_approval = operations.decision(op, "approve")
    operations.apply(op, second_approval)
    second = claim_and_start(fresh.stage_queue)
    assert json.loads(second.dependency_results_json)[0]["body"] == json.loads(stage_result)
    assert second.snapshot_hash == value.snapshot_hash
    fresh.stage_queue.complete(second.authority, result())
    accepted = operations.decision(op, "accept")
    operations.apply(op, accepted)
    operations.apply(op, accepted)
    detail = operations.read(op, services=fresh)
    assert detail["status"] == "succeeded" and detail["actions"] == []
    assert len(detail["decisions"]) == 3
    assert count(operations.db, "run_attempts") == 2
    snapshot = json.loads(fresh.read_context.execute(ReadContextInput(value.snapshot_id)).context_json)
    assert snapshot["snapshot"]["body"] == context
    assert snapshot["snapshot"]["checksum"] == checksum(context) == first.snapshot_hash
    assert sorted(item["kind"] for item in snapshot["artifacts"]) == ["decision"] * 3 + ["result"] * 2


def test_cancel_queued_waiting_and_active_notify_worker(operations):
    queued, _ = operations.prepare()
    operations.cancel(queued.operation_id)
    queue = operations.services.stage_queue
    assert queue.claim("worker", (EXAMPLE_STAGE,)) is None

    waiting, _ = operations.prepare(stages=(StageDefinition(EXAMPLE_STAGE, "Отчёт", "{}", "report", True),))
    decision = operations.decision(waiting.operation_id, "approve")
    operations.cancel(waiting.operation_id)
    expect_code("OPERATION_CANCELLED", lambda: operations.apply(waiting.operation_id, decision))

    active, _ = operations.prepare()
    activated, notified = Event(), Event()

    class Executor:
        def execute(self, value, stop):
            assert not hasattr(value, "lease_token")
            activated.set()
            assert stop.wait(3)
            notified.set()
            return result()

    worker = StageWorker(queue, "worker", {EXAMPLE_STAGE: Executor()}, heartbeat_seconds=0.2)
    with ThreadPoolExecutor(1) as pool:
        pending = pool.submit(worker.run_one)
        assert activated.wait(3)
        operations.cancel(active.operation_id)
        assert operations.read(active.operation_id)["status"] == "cancel_requested"
        assert notified.wait(3)
        assert pending.result(timeout=3)
    detail = operations.read(active.operation_id)
    assert detail["status"] == "cancelled" and detail["attempts"][0]["status"] == "cancelled"
    assert detail["actions"] == [] and detail["stages"][0]["result"] is None
    assert count(operations.db, "resume_versions") == 1
    assert count(operations.db, "run_results") == 0


def test_cancellation_and_completion_race(operations):
    queue = operations.services.stage_queue
    for _ in range(4):
        value, _ = operations.prepare()
        lease = claim_and_start(queue)
        barrier = Barrier(2)

        def completion():
            barrier.wait()
            try:
                queue.complete(lease.authority, result())
                return True
            except ApplicationError as error:
                assert error.code == "OPERATION_CANCELLED"
                return False

        with ThreadPoolExecutor(1) as pool:
            finishing = pool.submit(completion)
            barrier.wait()
            operations.cancel(value.operation_id)
            result_won = finishing.result(timeout=5)
        if not result_won:
            assert queue.heartbeat(lease.authority) is True
            queue.acknowledge_cancel(lease.authority)
        view = operations.read(value.operation_id)
        assert view["status"] == "cancelled"
        assert bool(view["stages"][0]["result"]) is result_won
        expect_code("OPERATION_CANCELLED", lambda: queue.complete(lease.authority, result()))
    assert count(operations.db, "resume_versions") == 1
    assert count(operations.db, "run_acceptance_events") == 0


def test_retry_budget_manual_retry_and_validation_error(operations):
    value, _ = operations.prepare()
    queue = operations.services.stage_queue
    for _ in range(3):
        lease = claim_and_start(queue)
        queue.fail(lease.authority, "EXECUTOR_NETWORK")
        make_available(operations.db, value.operation_id)
    failed = operations.read(value.operation_id)
    assert failed["status"] == "failed" and failed["actions"] == ["cancel", "retry"]
    assert all(attempt["error_code"] == "EXECUTOR_NETWORK" for attempt in failed["attempts"])
    api = create_app(operations.services, readiness=lambda: None, storage_status=lambda: {})
    with TestClient(api) as client:
        response = client.post(f"/api/operations/{value.operation_id}/retry", json={"actor": AUDIT.actor, "reason": AUDIT.reason})
        assert response.json()["status"] == "queued"
        assert client.post(f"/api/operations/{value.operation_id}/retry", json={"actor": AUDIT.actor, "reason": AUDIT.reason}).status_code == 409

    class Invalid:
        def execute(self, value, stop):
            return "Исполнитель вернул повреждённый JSON"

    assert StageWorker(queue, "worker", {EXAMPLE_STAGE: Invalid()}).run_one()
    detail = operations.read(value.operation_id)
    assert detail["status"] == "failed"
    assert [attempt["number"] for attempt in detail["attempts"]] == [1, 2, 3, 4]
    assert detail["attempts"][-1]["error_code"] == "EXECUTOR_RESPONSE_INVALID"
    assert len({attempt["input_hash"] for attempt in detail["attempts"]}) == 1
    assert queue.claim("worker", (EXAMPLE_STAGE,)) is None


def resume_ready(operations, document=None):
    value, _ = operations.prepare(stages=(StageDefinition("resume_proposal", "Черновик резюме", "{}", "resume"),))
    queue = operations.services.stage_queue
    lease = claim_and_start(queue, kind="resume_proposal")
    queue.complete(lease.authority, result({"document": document or operations.document}, kind="resume_proposal"))
    return value.operation_id, operations.decision(value.operation_id, "accept")


def test_outbox_redelivery_after_version_commit_and_mismatch(operations):
    op, decision = resume_ready(operations)
    operations.apply(op, decision)
    operations.apply(op, decision)
    expect_code("REQUEST_MISMATCH", lambda: operations.apply(op, replace(decision, audit=Audit(AUDIT.actor, "Другая причина"))))
    expect_code("OPERATION_STATE_CONFLICT", lambda: operations.cancel(op))
    pending = operations.read(op)
    assert pending["acceptance"]["status"] == "pending"
    assert pending["acceptance"]["version_id"] is None
    db = operations.db
    outbox = PostgresAcceptanceOutbox(db)
    consumer = AcceptResumeResultUseCase(PostgresSettingsReader(db), PostgresVersionWriter(db), PostgresVersionReader(db))
    (event,) = outbox.pending(20)
    # Процесс теряет связь после записи версии и до подтверждения доставки.
    class LostAck:
        def __getattr__(self, name):
            return getattr(outbox, name)

        def delivered(self, event, version_id):
            raise OperationalError("Подтверждение доставки потеряно")

    with pytest.raises(OperationalError):
        DeliverAcceptanceEventsUseCase(LostAck(), consumer).execute()
    assert count(db, "resume_versions") == 2
    assert count(db, "resume_acceptance_receipts") == 1
    assert operations.read(op)["acceptance"]["status"] == "pending"

    edited = json.loads(event.payload_json)
    edited["reason"] = "Другой запрос под тем же ключом"
    expect_code("REQUEST_MISMATCH", lambda: consumer.execute(replace(event, payload_json=canonical(edited))))
    expect_code("REQUEST_MISMATCH", lambda: consumer.execute(replace(event, payload_json=canonical(edited), request_hash=checksum(edited))))

    with ThreadPoolExecutor(2) as pool:
        delivered_again = list(pool.map(consumer.execute, (event, event)))
    fresh = build_services(Database(db.dsn), operations.files_root)
    assert fresh.deliver_acceptance_events.execute() == 1
    delivered_id = operations.read(op, services=fresh)["acceptance"]["version_id"]
    assert delivered_again == [delivered_id] * 2
    assert operations.read(op, services=fresh)["acceptance"]["status"] == "delivered"
    assert fresh.deliver_acceptance_events.execute() == 0
    assert count(db, "resume_versions") == 2
    assert count(db, "run_acceptance_events") == 1
    assert count(db, "resume_acceptance_receipts") == 1


def test_accept_and_cancel_are_serialized_and_delivery_errors_visible(operations):
    op, decision = resume_ready(operations)
    barrier = Barrier(2)

    def accept():
        barrier.wait()
        try:
            operations.apply(op, decision)
        except ApplicationError as error:
            assert error.code == "OPERATION_CANCELLED"

    with ThreadPoolExecutor(1) as pool:
        future = pool.submit(accept)
        barrier.wait()
        try:
            operations.cancel(op)
        except ApplicationError as error:
            assert error.code == "OPERATION_STATE_CONFLICT"
        future.result(timeout=5)
    view = operations.read(op)
    assert (view["status"], bool(view["acceptance"])) in {("cancelled", False), ("succeeded", True)}
    initial_events = count(operations.db, "run_acceptance_events")
    operations.services.deliver_acceptance_events.execute()
    assert count(operations.db, "resume_versions") == 1 + initial_events

    retry_op, retry_decision = resume_ready(operations)
    operations.apply(retry_op, retry_decision)

    class Unreachable:
        def execute(self, event):
            raise ConnectionError("Хранилище версий недоступно")

    outbox = PostgresAcceptanceOutbox(operations.db)
    assert DeliverAcceptanceEventsUseCase(outbox, Unreachable()).execute() == 0
    assert operations.read(retry_op)["acceptance"]["status"] == "retrying"
    assert operations.read(retry_op)["acceptance"]["version_id"] is None
    with operations.db.connection() as conn:
        conn.execute("UPDATE run_acceptance_events SET available_at=clock_timestamp() WHERE operation_id=%s", (retry_op,))
    assert operations.services.deliver_acceptance_events.execute() == 1

    bad_op, bad_decision = resume_ready(operations)
    operations.apply(bad_op, bad_decision)

    class Rejected:
        def execute(self, event):
            raise ApplicationError("DOCUMENT_INVALID", "Потребитель отклонил результат.")

    assert DeliverAcceptanceEventsUseCase(outbox, Rejected()).execute() == 0
    failed = operations.read(bad_op)["acceptance"]
    assert failed["status"] == "failed" and failed["version_id"] is None
    assert failed["error_code"] == "ACCEPTANCE_REJECTED"
    assert operations.services.deliver_acceptance_events.execute() == 0
    assert count(operations.db, "resume_versions") == 2 + initial_events


def test_invalid_resume_is_a_stage_error_without_acceptance(operations):
    value, _ = operations.prepare(stages=(StageDefinition("resume_proposal", "Черновик резюме", "{}", "resume"),))

    class WrongDocument:
        def execute(self, value, stop):
            return result({"document": {**operations.document, "sections": {}}}, kind="resume_proposal")

    assert StageWorker(operations.services.stage_queue, "worker", {"resume_proposal": WrongDocument()}).run_one()
    view = operations.read(value.operation_id)
    assert view["status"] == "failed"
    assert view["attempts"][0]["error_code"] == "EXECUTOR_RESPONSE_INVALID"
    assert view["decision_target"] is None and view["acceptance"] is None
    assert count(operations.db, "run_results") == 0


class InterruptedExecutor:
    def __init__(self, entered):
        self.entered = entered

    def execute(self, value, stop):
        self.entered.set()
        stop.wait(5)
        return result()


def child_worker(dsn, entered):
    queue = PostgresStageQueue(Database(dsn), lease=timedelta(seconds=0.45))
    StageWorker(queue, "child-worker", {EXAMPLE_STAGE: InterruptedExecutor(entered)}, heartbeat_seconds=0.12).run_one()


def test_killed_worker_api_restart_transport_error_and_lost_result_ack(operations):
    value, _ = operations.prepare()
    ctx = multiprocessing.get_context("spawn")
    called = ctx.Event()
    child = ctx.Process(target=child_worker, args=(operations.db.dsn, called))
    original = create_app(operations.services, readiness=lambda: None, storage_status=lambda: {})
    endpoint = f"/api/operations/{value.operation_id}"
    with TestClient(original) as original_api:
        child.start()
        try:
            assert called.wait(8)
            assert original_api.get(endpoint).json()["status"] == "running"
        finally:
            child.kill()
            child.join(timeout=5)
    assert child.exitcode is not None and child.exitcode < 0

    fresh = build_services(Database(operations.db.dsn), operations.files_root)
    api = create_app(fresh, readiness=lambda: None, storage_status=lambda: {}, execution_maintenance=True)
    with TestClient(api) as client:
        wait_until(lambda: client.get(endpoint).json()["status"] == "queued")
        queue = fresh.stage_queue

        class DropConnection(BaseHTTPRequestHandler):
            def do_GET(self):
                # TCP принят, затем соединение закрывается до ответа.
                self.close_connection = True

        with HTTPServer(("127.0.0.1", 0), DropConnection) as server:
            network = Thread(target=server.handle_request, daemon=True)
            network.start()

            class UnavailableExecutor:
                def execute(self, value, stop):
                    connection = HTTPConnection(*server.server_address, timeout=2)
                    try:
                        connection.request("GET", "/result")
                        return connection.getresponse().read().decode()
                    finally:
                        connection.close()

            assert StageWorker(queue, "replacement-1", {EXAMPLE_STAGE: UnavailableExecutor()}).run_one()
            network.join(timeout=3)
        assert operations.read(value.operation_id)["attempts"][-1]["error_code"] == "EXECUTOR_NETWORK"
        make_available(operations.db, value.operation_id)

        class ReliableExecutor:
            def execute(self, value, stop):
                return result()

        class LoseFirstAck:
            lost = False

            def __getattr__(self, name):
                return getattr(queue, name)

            def complete(self, authority, answer):
                result_id = queue.complete(authority, answer)
                if not self.lost:
                    self.lost = True
                    raise OperationalError("Связь прервалась после записи")
                return result_id

        finish_queue = LoseFirstAck()
        assert StageWorker(finish_queue, "replacement-2", {EXAMPLE_STAGE: ReliableExecutor()}, poll_seconds=0.02).run_one()
        assert finish_queue.lost
        view = client.get(endpoint).json()
        assert [attempt["status"] for attempt in view["attempts"]] == ["expired", "failed", "succeeded"]
        decision = operations.decision(value.operation_id, "accept")
        assert client.post(endpoint + "/decisions", json=decision.body()).json()["status"] == "succeeded"
    assert count(operations.db, "run_results") == 1
    assert count(operations.db, "run_decisions") == 1
