"""Полномочия попыток, переходы и неизменяемые входы очереди."""

from dataclasses import dataclass
from datetime import timedelta
import json
from random import uniform

from foundary.common import ApplicationError, Audit, canonical, checksum, new_id, require_uuid
from foundary.resumes.domain.validation import validate_document
from foundary.runs.domain.snapshot import safe_context

LEASE = timedelta(seconds=60)
HEARTBEAT = 20
POLL = 2
STAGE_TIMEOUT = timedelta(seconds=300)
MAX_AUTOMATIC_ATTEMPTS = 3
MAX_RESULT_BYTES = 2 * 1024 * 1024

TRANSITIONS = {
    "operation": {
        "preparing": {"queued", "waiting_decision", "cancelled"},
        "queued": {"running", "cancelled", "failed"},
        "running": {"queued", "waiting_decision", "failed", "cancel_requested"},
        "waiting_decision": {"queued", "succeeded", "cancelled"},
        "failed": {"queued", "cancelled"},
        "cancel_requested": {"cancelled"},
    },
    "stage": {
        "pending": {"ready", "waiting_decision", "cancelled"},
        "ready": {"leased", "failed", "cancelled"},
        "leased": {"ready", "waiting_decision", "succeeded", "failed", "cancelled"},
        "waiting_decision": {"ready", "succeeded", "cancelled"},
        "failed": {"ready", "cancelled"},
    },
    "attempt": {
        "leased": {"running", "expired", "cancelled"},
        "running": {"succeeded", "failed", "expired", "cancelled"},
    },
}
INITIAL = {"operation": "preparing", "stage": "pending", "attempt": "leased"}

ERROR_MESSAGES = {
    "LEASE_EXPIRED": "Аренда истекла. Исполнитель больше не может сохранить ответ.",
    "STAGE_DEADLINE": "Истекло общее время выполнения этапа.",
    "PROVIDER_UNAUTHORIZED": "Провайдер отклонил доступ. Проверьте ключ и права модели.",
    "PROVIDER_ADDRESS_INVALID": "Проверьте полный адрес API и доступность указанной модели.",
    "CREDENTIAL_STORE_LOCKED": "Хранилище ключей закрыто. Проверьте файл master key.",
    "CREDENTIAL_REQUIRED": "Введите сохранённый ключ подключения для повтора.",
    "CREDENTIAL_ENDPOINT_CHANGED": "Ключ для адреса из снимка недоступен. Выберите подключение в новом запуске.",
    "RUNNER_UNAUTHORIZED": "Codex потерял авторизацию. Выполните codex login на хосте.",
    "EXECUTOR_TIMEOUT": "Исполнитель не ответил за отведённое время.",
    "EXECUTOR_NETWORK": "Связь с исполнителем прервалась.",
    "EXECUTOR_RATE_LIMIT": "Исполнитель временно ограничил число запросов.",
    "EXECUTOR_UNAVAILABLE": "Исполнитель недоступен.",
    "EXECUTOR_RESPONSE_INVALID": "Ответ исполнителя не прошёл проверку.",
    "RESUME_PARSE_FORMAT_INVALID": "Модель вернула ответ с некорректным JSON или без обязательных полей разбора.",
    "RESUME_PARSE_STRUCTURE_INVALID": "Разделы, типы полей или связи в ответе модели не соответствуют структуре резюме.",
    "RESUME_PARSE_EVIDENCE_INVALID": "Факты в ответе модели не подтверждаются цитатами из исходника.",
    "EXECUTOR_FAILED": "Исполнитель завершил этап с ошибкой.",
    "EXTERNAL_OUTCOME_UNKNOWN": "Итог внешнего действия неизвестен. Проверьте его перед повтором.",
    "ACCEPTANCE_UNAVAILABLE": "Связь с хранилищем версий прервалась. Доставка будет повторена.",
    "ACCEPTANCE_REJECTED": "Хранилище версий отклонило принятие. Проверьте входы и журнал.",
}
TRANSIENT_ERRORS = {"EXECUTOR_NETWORK", "EXECUTOR_RATE_LIMIT", "EXECUTOR_TIMEOUT", "LEASE_EXPIRED"}


def check_transition(scope, before, after):
    allowed = {INITIAL[scope]} if before is None else TRANSITIONS[scope].get(before, set())
    if after not in allowed:
        raise ApplicationError("OPERATION_STATE_CONFLICT", "Действие недоступно в текущем состоянии.", 409)


def state_conflict():
    raise ApplicationError("OPERATION_STATE_CONFLICT", "Действие недоступно в текущем состоянии.", 409)


def cancelled_error():
    raise ApplicationError("OPERATION_CANCELLED", "Операция отменена. Ответ не сохранён.", 409)


def stale_attempt():
    raise ApplicationError("ATTEMPT_STALE", "Полномочия попытки истекли или сменились.", 409)


def assert_request_hash(existing, supplied):
    if existing != supplied:
        raise ApplicationError("REQUEST_MISMATCH", "Этот идентификатор уже использован с другим содержимым.", 409)


def assert_result_hash(existing, supplied):
    if existing != supplied:
        raise ApplicationError("RESULT_MISMATCH", "Попытка уже сохранила другой ответ.", 409)


def retry_at(now, deadline_at, attempt_count, error_code):
    if error_code not in TRANSIENT_ERRORS or attempt_count >= MAX_AUTOMATIC_ATTEMPTS:
        return None
    delay = 0 if error_code == "LEASE_EXPIRED" else 2 ** attempt_count * uniform(0.8, 1.2)
    available_at = now + timedelta(seconds=delay)
    return available_at if available_at < deadline_at else None


@dataclass(frozen=True)
class StageDefinition:
    kind: str
    title: str
    input_json: str
    review: str = "none"
    approval_required: bool = False


@dataclass(frozen=True)
class PreparedStage:
    stage_id: str
    definition: StageDefinition
    input_hash: str


@dataclass(frozen=True)
class OperationDefinition:
    operation_id: str
    snapshot_id: str
    snapshot_hash: str
    operation_type: str
    request_id: str
    stages: tuple[PreparedStage, ...]
    input_hash: str
    audit: Audit


def prepare_operation(operation_id, snapshot_id, snapshot_hash, operation_type, request_id, stages, audit):
    for identity in (operation_id, snapshot_id, request_id):
        require_uuid(identity)
    if not operation_type.strip() or len(operation_type) > 100 or not 1 <= len(stages) <= 50:
        raise ApplicationError("OPERATION_INPUT_INVALID", "Укажите тип операции и от одного до пятидесяти этапов.")
    serialized = []
    for position, stage in enumerate(stages):
        final = position == len(stages) - 1
        if not stage.kind.strip() or not stage.title.strip() or len(stage.kind) > 100 or len(stage.title) > 180:
            raise ApplicationError("OPERATION_INPUT_INVALID", "У этапа должны быть тип и название.")
        if stage.review not in ({"resume", "report"} if final else {"none", "advance"}):
            raise ApplicationError("OPERATION_INPUT_INVALID", "Последний этап требует принятия результата, промежуточный может ждать решения о продолжении.")
        body = json.loads(stage.input_json)
        if not isinstance(body, dict):
            raise ApplicationError("OPERATION_INPUT_INVALID", "Вход этапа должен быть объектом.")
        safe_context(body)
        serialized.append({"kind": stage.kind, "title": stage.title, "input": body,
                           "review": stage.review, "approval_required": stage.approval_required})
    stages_with_ids = tuple(PreparedStage(new_id(), stage, checksum({"snapshot_hash": snapshot_hash, "stage": item}))
                            for stage, item in zip(stages, serialized, strict=True))
    return OperationDefinition(operation_id, snapshot_id, snapshot_hash, operation_type, request_id, stages_with_ids,
                               checksum({"snapshot_hash": snapshot_hash, "stages": serialized}), audit)


@dataclass(frozen=True)
class AttemptAuthority:
    operation_id: str
    stage_id: str
    attempt_id: str
    worker_id: str
    lease_token: str
    fencing_counter: int


@dataclass(frozen=True)
class StageLease:
    authority: AttemptAuthority
    kind: str
    input_hash: str
    input_json: str
    snapshot_json: str
    snapshot_id: str
    snapshot_hash: str
    dependency_results_json: str
    decisions_json: str
    lease_seconds: float
    deadline_seconds: float
    correlation_id: str | None = None


@dataclass(frozen=True)
class Decision:
    decision_id: str
    stage_id: str
    expected_revision: int
    snapshot_hash: str
    target_hash: str
    action: str
    audit: Audit
    selection_json: str = "{}"

    def body(self):
        require_uuid(self.decision_id)
        require_uuid(self.stage_id)
        if self.audit.actor != "local_operator" or self.action not in {"approve", "accept", "reject"}:
            raise ApplicationError("DECISION_INVALID", "Укажите явное решение локального оператора.")
        selection = json.loads(self.selection_json)
        safe_context(selection)
        return {"decision_id": self.decision_id, "stage_id": self.stage_id, "expected_revision": self.expected_revision,
                "snapshot_hash": self.snapshot_hash, "target_hash": self.target_hash, "action": self.action,
                "actor": self.audit.actor, "reason": self.audit.reason, "selection": selection}


def validate_result(kind, result_json):
    if len(result_json.encode()) > MAX_RESULT_BYTES:
        raise ApplicationError("EXECUTOR_RESPONSE_INVALID", "Ответ больше допустимых 2 МиБ.")
    try:
        result = json.loads(result_json)
    except (ValueError, RecursionError):
        raise ApplicationError("EXECUTOR_RESPONSE_INVALID", "Ответ должен быть корректным JSON.") from None
    if (not isinstance(result, dict) or set(result) != {"kind", "payload", "warnings"} or result["kind"] != kind
            or not isinstance(result["payload"], dict) or not isinstance(result["warnings"], list)
            or any(not isinstance(warning, str) for warning in result["warnings"])):
        raise ApplicationError("EXECUTOR_RESPONSE_INVALID", "Ответ не соответствует виду и схеме этапа.")
    safe_context(result)
    canonical(result)
    return result


def validate_resume_proposal(result, snapshot_body):
    document = result["payload"].get("document")
    source = snapshot_body["source_document"]
    try:
        if isinstance(source, dict):
            for identity in ("resume_id", "candidate_id"):
                if document.get(identity) != source.get(identity):
                    raise ApplicationError("DOCUMENT_INVALID", "Результат относится к другому резюме.")
        validate_document(snapshot_body["definition"], document)
        for identity in ("resume_id", "candidate_id", "document_id", "structure_revision_id"):
            require_uuid(document[identity])
        for entity in document["entities"]:
            require_uuid(entity["id"])
    except (ApplicationError, AttributeError) as error:
        details = error.details if isinstance(error, ApplicationError) else ()
        raise ApplicationError("EXECUTOR_RESPONSE_INVALID", "Черновик не соответствует структуре из снимка.",
                               details=details) from None
