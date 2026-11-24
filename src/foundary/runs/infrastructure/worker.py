"""Один цикл исполнителя с heartbeat, прерыванием и повтором доставки ответа."""

from contextvars import copy_context
from queue import Empty, SimpleQueue
from threading import Event, Thread
from time import monotonic, sleep
from psycopg import OperationalError

from foundary.common import ApplicationError
from foundary.runs.application.execution import StageQueue
from foundary.runs.application.executor import ExecuteStageInput, StageExecutionError, StageExecutor
from foundary.runs.domain.execution import HEARTBEAT, POLL
from foundary.runtime_logging import log_context

RESULT_FAILURE_KIND = {
    "structure": "RESUME_PARSE_STRUCTURE_INVALID",
    "evidence": "RESUME_PARSE_EVIDENCE_INVALID",
}


class StageWorker:
    def __init__(self, queue: StageQueue, worker_id: str, executors: dict[str, StageExecutor], *,
                 heartbeat_seconds=HEARTBEAT, poll_seconds=POLL):
        self.queue = queue
        self.worker_id = worker_id
        self.executors = dict(executors)
        self.heartbeat_seconds = heartbeat_seconds
        self.poll_seconds = poll_seconds

    def run_one(self) -> bool:
        self.queue.recover_expired()
        claim_started = monotonic()
        lease = self.queue.claim(self.worker_id, tuple(self.executors))
        if lease is None:
            return False
        authority = lease.authority
        try:
            self.queue.start(authority)
        except ApplicationError as error:
            if error.code == "OPERATION_CANCELLED":
                self._acknowledge_cancel(authority)
            elif error.code != "ATTEMPT_STALE":
                raise
            return True

        deadline = claim_started + lease.deadline_seconds
        expires_at = claim_started + lease.lease_seconds
        value = ExecuteStageInput(authority.operation_id, authority.stage_id, authority.attempt_id,
                                  authority.fencing_counter, lease.kind, lease.input_hash, lease.input_json,
                                  lease.snapshot_id, lease.snapshot_hash, lease.snapshot_json,
                                  lease.dependency_results_json, lease.decisions_json, lease.deadline_seconds)
        stop = Event()
        responses = SimpleQueue()

        def execute():
            try:
                result = self.executors[lease.kind].execute(value, stop)
                responses.put((result, None) if isinstance(result, str) else (None, "EXECUTOR_RESPONSE_INVALID"))
            except StageExecutionError as error:
                responses.put((None, error.code))
            except TimeoutError:
                responses.put((None, "EXECUTOR_TIMEOUT"))
            except ConnectionError:
                responses.put((None, "EXECUTOR_NETWORK"))
            except Exception:
                responses.put((None, "EXECUTOR_FAILED"))

        with log_context(
            correlation_id=lease.correlation_id or authority.operation_id,
            run_id=lease.snapshot_id, operation_id=authority.operation_id, stage_id=authority.stage_id,
            attempt_id=authority.attempt_id, attempt_number=authority.fencing_counter, stage=lease.kind,
        ):
            context = copy_context()
        Thread(target=context.run, args=(execute,), name=f"foundary-stage-{authority.attempt_id}", daemon=True).start()
        try:
            outcome = self._monitor(authority, responses, stop, deadline, expires_at, lease.lease_seconds)
            if outcome:
                self._persist(authority, *outcome, deadline)
        finally:
            stop.set()
        return True

    def _monitor(self, authority, responses, stop, deadline, expires_at, lease_seconds):
        heartbeat_at = monotonic() + self.heartbeat_seconds
        while monotonic() < expires_at:
            try:
                outcome = responses.get(timeout=max(0, min(heartbeat_at, expires_at) - monotonic()))
            except Empty:
                pass
            else:
                if stop.is_set():
                    self._acknowledge_cancel(authority)
                    return None
                return outcome
            if stop.is_set():
                heartbeat_at = expires_at
                continue
            if monotonic() >= expires_at:
                break
            heartbeat_started = monotonic()
            try:
                if self.queue.heartbeat(authority):
                    stop.set()
                else:
                    expires_at = min(heartbeat_started + lease_seconds, deadline)
                heartbeat_at = monotonic() + self.heartbeat_seconds
            except OperationalError:
                heartbeat_at = monotonic() + self.poll_seconds
            except ApplicationError as error:
                if error.code not in {"ATTEMPT_STALE", "OPERATION_CANCELLED"}:
                    raise
                return None
        return None

    def _persist(self, authority, result, code, deadline):
        # После потери подтверждения повторяем тот же ответ с теми же полномочиями.
        while True:
            try:
                if code:
                    self.queue.fail(authority, code)
                else:
                    self.queue.complete(authority, result)
                return
            except OperationalError:
                delay = min(self.poll_seconds, deadline - monotonic())
                if delay <= 0:
                    return
                sleep(delay)
            except ApplicationError as error:
                if error.code == "OPERATION_CANCELLED":
                    self._acknowledge_cancel(authority)
                    return
                if error.code == "ATTEMPT_STALE":
                    return
                if error.code not in {"EXECUTOR_RESPONSE_INVALID", "DOCUMENT_INVALID", "SECRET_IN_CONTEXT"} or code:
                    raise
                reason = next((detail.get("resume_parse_failure") for detail in error.details
                               if detail.get("resume_parse_failure") in RESULT_FAILURE_KIND), None)
                code = RESULT_FAILURE_KIND.get(reason, "EXECUTOR_RESPONSE_INVALID")

    def _acknowledge_cancel(self, authority):
        try:
            self.queue.acknowledge_cancel(authority)
        except OperationalError:
            # Истечение сохранённой аренды закроет отмену при недоступной БД.
            return
        except ApplicationError as error:
            if error.code != "ATTEMPT_STALE":
                raise
