"""Неизменяемый контекст запуска и отдельные поздние артефакты."""

from dataclasses import dataclass
from typing import Protocol
from foundary.common import ApplicationError, Audit, canonical, checksum, require_uuid
from foundary.resumes.domain.adaptation_plan import OPERATION_KIND as ADAPTATION_OPERATION
from foundary.runs.domain.connection import LOCAL_PROVIDER_HOSTS

FORBIDDEN = {"api_key", "apikey", "password", "authorization", "cookie", "cookies", "lease_token", "access_token", "refresh_token", "ciphertext", "master_key", "session_path", "credential"}
EXECUTOR_FIELDS = {"kind", "adapter_type", "connection_id", "revision_id", "model", "endpoint", "parameters", "prompt_version", "methodology_version", "algorithm_version", "response_schema_version", "credential_required"}


def safe_context(value):
    if isinstance(value, dict):
        if any(str(k).lower() in FORBIDDEN for k in value):
            raise ApplicationError("SECRET_IN_CONTEXT", "Секретные поля не допускаются в истории операции.")
        for item in value.values():
            safe_context(item)
    elif isinstance(value, list):
        for item in value:
            safe_context(item)


@dataclass(frozen=True)
class RunSnapshot:
    snapshot_id: str
    operation_id: str
    body_json: str
    checksum: str
    audit: Audit
    managed_executor: bool = False


@dataclass(frozen=True)
class RunArtifact:
    artifact_id: str
    snapshot_id: str
    kind: str
    body_json: str
    checksum: str
    audit: Audit


class SnapshotWriteRepository(Protocol):
    def append(self, snapshot: RunSnapshot) -> None: ...


class ArtifactWriteRepository(Protocol):
    def append(self, artifact: RunArtifact) -> None: ...


def create_snapshot(snapshot_id, operation_id, body, actor, reason, *, managed_executor=False):
    require_uuid(snapshot_id)
    require_uuid(operation_id)
    required = {"format_version", "operation_kind", "generated_at", "source_document", "source_files", "definition", "effective_rules", "profile", "policy", "demand", "executor", "response_schema_version"}
    if isinstance(body, dict) and body.get("operation_kind") == ADAPTATION_OPERATION:
        required.add("adaptation")
    if set(body) != required or body["format_version"] != "1.0":
        raise ApplicationError("SNAPSHOT_INVALID", "Нужны полные неизменяемые входы запуска версии 1.0.")
    executor = body["executor"]
    if not isinstance(executor, dict) or set(executor) - EXECUTOR_FIELDS or not {"kind", "adapter_type", "connection_id", "model", "parameters"} <= set(executor):
        raise ApplicationError("EXECUTOR_CONFIG_INVALID", "Недопустимые поля конфигурации исполнителя.")
    if "credential_required" in executor and type(executor["credential_required"]) is not bool:
        raise ApplicationError("EXECUTOR_CONFIG_INVALID", "Недопустимая настройка ключа подключения.")
    if not isinstance(executor["parameters"], dict) or set(executor["parameters"]) - {"temperature", "top_p", "max_tokens", "seed"}:
        raise ApplicationError("EXECUTOR_CONFIG_INVALID", "Неподдержанные параметры генерации.")
    from urllib.parse import urlsplit
    endpoint = executor.get("endpoint")
    if endpoint is not None:
        if not isinstance(endpoint, str) or not endpoint.strip():
            raise ApplicationError("EXECUTOR_CONFIG_INVALID", "Укажите корректный адрес исполнителя.")
        try:
            url = urlsplit(endpoint)
            hostname = url.hostname
        except ValueError:
            raise ApplicationError("EXECUTOR_CONFIG_INVALID", "Укажите корректный адрес исполнителя.") from None
        if url.scheme not in {"http", "https"} or not hostname or url.username or url.password or url.query or url.fragment:
            raise ApplicationError("EXECUTOR_CONFIG_INVALID", "Адрес не должен содержать секреты и параметры запроса.")
        local_hosts = LOCAL_PROVIDER_HOSTS if managed_executor else {"127.0.0.1", "localhost", "::1"}
        if url.scheme == "http" and hostname not in local_hosts:
            raise ApplicationError("EXECUTOR_CONFIG_INVALID", "Внешний адрес исполнителя требует HTTPS.")
    for key, value in executor["parameters"].items():
        if type(value) not in {int, float} or not float("-inf") < value < float("inf"):
            raise ApplicationError("EXECUTOR_CONFIG_INVALID", "Параметры генерации должны быть конечными числами.")
        if key in {"max_tokens", "seed"} and type(value) is not int:
            raise ApplicationError("EXECUTOR_CONFIG_INVALID", "Лимит и seed должны быть целыми числами.")
    safe_context(body)
    return RunSnapshot(snapshot_id, operation_id, canonical(body), checksum(body), Audit(actor, reason), managed_executor)


def create_artifact(artifact_id, snapshot_id, kind, body, actor, reason):
    require_uuid(artifact_id)
    require_uuid(snapshot_id)
    if kind not in {"plan", "enrichment", "decision", "report", "result", "change_log", "legacy_context"}:
        raise ApplicationError("ARTIFACT_KIND_INVALID", "Неизвестный вид артефакта.")
    safe_context(body)
    return RunArtifact(artifact_id, snapshot_id, kind, canonical(body), checksum(body), Audit(actor, reason))
