"""Один цикл исполнителя с heartbeat, прерыванием и повтором доставки ответа."""

from contextvars import copy_context
from dataclasses import replace
import json
from queue import Empty, SimpleQueue
from threading import Event, Thread
from time import monotonic, sleep

from psycopg import OperationalError

from foundary.common import ApplicationError, canonical
from foundary.resumes.domain.parse_dates import add_current_job_end
from foundary.runs.application.execution import StageQueue
from foundary.runs.application.executor import (
    ExecuteStageInput, RESUME_PARSE_REPAIRABLE, StageExecutionError, StageExecutor, result_error_code,
)
from foundary.runs.domain.execution import HEARTBEAT, POLL
from foundary.runtime_logging import log_context

RESUME_PARSE_INSTRUCTIONS = (
    "Для текстового поля, в том числе описания проекта или обязанностей, скопируй один непрерывный фрагмент "
    "исходника длиной до 4000 символов целиком в значение и в цитату. "
    "Не объединяй разнесённые фрагменты в одно текстовое поле. "
    "Для списка сохраняй отдельные значения и отдельные подтверждающие цитаты. "
    "Когда точного подтверждения нет, пропусти поле и задай вопрос оператору. "
    "Даты и числа возвращай в типах, указанных в структуре. "
    "Для текущего места работы укажи дату окончания present и процитируй фразу «по настоящее время» из исходника."
)
RESUME_PARSE_CORRECTIONS = {
    "RESUME_PARSE_EVIDENCE_INVALID": "Скопируй значения и цитаты из исходника дословно. Исключи неподтверждённые значения.",
    "RESUME_PARSE_STRUCTURE_INVALID": "Сверь все разделы, типы записей, ключи полей и связи с definition. "
                                      "Каждая запись должна принадлежать одному разделу или родительской записи.",
    "RESUME_PARSE_FORMAT_INVALID": "Верни полный JSON с document, sources и questions строго по схеме из запроса.",
}


def resume_parse_request(value, correction, deadline):
    stage_input = json.loads(value.input_json)
    stage_input["instructions"] = stage_input["instructions"] + " " + RESUME_PARSE_INSTRUCTIONS
    if correction:
        stage_input["validation_feedback"] = RESUME_PARSE_CORRECTIONS[correction]
    return replace(value, input_json=canonical(stage_input), deadline_seconds=max(0, deadline - monotonic()))


def ground_resume_parse_result(value, result):
    try:
        envelope = json.loads(result)
    except (ValueError, RecursionError):
        return result
    if not isinstance(envelope, dict) or not isinstance(envelope.get("payload"), dict):
        return result
    snapshot = json.loads(value.snapshot_json)
    if add_current_job_end(envelope["payload"], snapshot["definition"], snapshot["source_document"]["text"]):
        return canonical(envelope)
    return result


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

        def execute(request):
            try:
                result = self.executors[lease.kind].execute(request, stop)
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
        resume_parse = lease.kind == "resume_parse" and json.loads(value.input_json).get("contract") == "resume-import/parse/1.0"
        try:
            correction = None
            for allow_correction in (resume_parse, False):
                request = resume_parse_request(value, correction, deadline) if resume_parse else value
                Thread(target=context.copy().run, args=(execute, request),
                       name=f"foundary-stage-{authority.attempt_id}", daemon=True).start()
                outcome, expires_at = self._monitor(authority, responses, stop, deadline, expires_at, lease.lease_seconds)
                if outcome is None:
                    break
                result, code = outcome
                if resume_parse and result:
                    result = ground_resume_parse_result(value, result)
                if correction and code == "EXECUTOR_FAILED":
                    code = correction
                correction = self._persist(authority, result, code, deadline, resume_parse=resume_parse,
                                           allow_correction=allow_correction)
                if correction is None:
                    break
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
                    return None, expires_at
                return outcome, expires_at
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
                return None, expires_at
        return None, expires_at

    def _persist(self, authority, result, code, deadline, *, resume_parse, allow_correction):
        # После потери подтверждения повторяем тот же ответ с теми же полномочиями.
        if resume_parse and code == "EXECUTOR_RESPONSE_INVALID":
            code = "RESUME_PARSE_FORMAT_INVALID"
        while True:
            try:
                if code:
                    if allow_correction and code in RESUME_PARSE_REPAIRABLE and monotonic() < deadline:
                        return code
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
                validation_code = result_error_code(error)
                if code or validation_code not in RESUME_PARSE_REPAIRABLE | {
                    "EXECUTOR_RESPONSE_INVALID", "DOCUMENT_INVALID", "SECRET_IN_CONTEXT",
                }:
                    raise
                code = validation_code if validation_code in RESUME_PARSE_REPAIRABLE else "EXECUTOR_RESPONSE_INVALID"

    def _acknowledge_cancel(self, authority):
        try:
            self.queue.acknowledge_cancel(authority)
        except OperationalError:
            # Истечение сохранённой аренды закроет отмену при недоступной БД.
            return
        except ApplicationError as error:
            if error.code != "ATTEMPT_STALE":
                raise
