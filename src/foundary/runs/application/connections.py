"""Сохранение, диагностика и фиксация выбора подключения."""

from dataclasses import dataclass, field
import re
from typing import Protocol

from foundary.common import ApplicationError, new_id, require_uuid
from foundary.runs.domain.connection import CODEX, Connection, ConnectionWriter, SealedCredential, configure_connection
from foundary.runs.domain.model_result import payload_schema

CREDENTIAL_FORMAT = re.compile(r"[A-Za-z0-9._~+/=-]{1,4096}")
CONNECTION_MESSAGES = {
    "READY": "Подключение готово.",
    "NOT_CHECKED": "Выполните проверку готовности.",
    "CHECK_EXPIRED": "Проверьте готовность ещё раз.",
    "RUNNER_OFFLINE": "Codex runner не запущен или потерял связь с приложением.",
    "RUNNER_UNAUTHORIZED": "Авторизуйте Codex CLI на хосте командой codex login.",
    "RUNNER_CLI_MISSING": "Установите Codex CLI на хосте.",
    "RUNNER_ISOLATION_UNAVAILABLE": "Codex CLI не смог запустить изолированную среду.",
    "RUNNER_MODEL_UNSUPPORTED": "Запущенный runner не настроен на выбранную модель.",
    "CREDENTIAL_STORE_LOCKED": "Хранилище ключей закрыто. Проверьте файл master key.",
    "CREDENTIAL_REQUIRED": "Введите сохранённый ключ подключения для повтора.",
    "CREDENTIAL_ENDPOINT_CHANGED": "Ключ для адреса из снимка недоступен. Выберите подключение в новом запуске.",
    "PROVIDER_UNAUTHORIZED": "Провайдер отклонил доступ. Проверьте ключ и права модели.",
    "PROVIDER_ADDRESS_INVALID": "Проверьте полный адрес API и доступность указанной модели.",
    "EXECUTOR_NETWORK": "Не удалось связаться с провайдером. Проверьте адрес и сеть.",
    "EXECUTOR_TIMEOUT": "Провайдер не ответил за отведённое время.",
    "EXECUTOR_RATE_LIMIT": "Провайдер ограничил число запросов.",
    "EXECUTOR_RESPONSE_INVALID": "Ответ провайдера не соответствует протоколу.",
    "EXECUTOR_FAILED": "Провайдер отклонил запрос. Проверьте модель и протокол.",
}


class ConnectionReader(Protocol):
    def list(self) -> list[dict]: ...
    def get(self, connection_id: str) -> dict: ...


class CredentialVault(Protocol):
    def seal(self, connection_id: str, key: str) -> SealedCredential: ...
    def open(self, connection_id: str, sealed: SealedCredential) -> str: ...
    def ensure_available(self) -> None: ...


class ProviderProbe(Protocol):
    def probe(self, connection: dict) -> None: ...
    def credential_for(self, connection: dict) -> str | None: ...


class RunnerReader(Protocol):
    def active(self) -> list[dict]: ...


@dataclass(frozen=True)
class SaveConnection:
    name: str
    adapter_type: str
    model: str
    endpoint: str | None
    expected_revision: str | None = None
    key: str | None = field(default=None, repr=False)
    clear_key: bool = False


def readiness(code):
    return {"ready": code == "READY", "code": code, "message": CONNECTION_MESSAGES[code]}


class ConnectionAvailability:
    def __init__(self, reader: ConnectionReader, runners: RunnerReader, vault: CredentialVault, probe: ProviderProbe):
        self.reader = reader
        self.runners = runners
        self.vault = vault
        self.probe = probe

    def runner(self, model=None, active=None):
        active = self.runners.active() if active is None else active
        ready = [runner for runner in active if runner["state"] == "ready"]
        if any(model is None or model in runner["models"] for runner in ready):
            return readiness("READY")
        if ready:
            return readiness("RUNNER_MODEL_UNSUPPORTED")
        if active:
            return readiness({
                "cli_missing": "RUNNER_CLI_MISSING", "unauthorized": "RUNNER_UNAUTHORIZED",
                "isolation_unavailable": "RUNNER_ISOLATION_UNAVAILABLE",
            }[active[0]["state"]])
        return readiness("RUNNER_OFFLINE")

    def require_ready(self, config, kinds):
        for kind in kinds:
            payload_schema(kind)
        if config["adapter_type"] == CODEX:
            state = self.runner(config["model"])
            if not state["ready"]:
                raise ApplicationError(state["code"], state["message"], 503)
            return
        self.probe.credential_for(config)
        current = self.reader.get(config["connection_id"])
        if current["endpoint"] != config["endpoint"]:
            raise ApplicationError("CREDENTIAL_ENDPOINT_CHANGED", CONNECTION_MESSAGES["CREDENTIAL_ENDPOINT_CHANGED"], 409)
        if config["credential_required"] and not current["credential"]["configured"]:
            raise ApplicationError("CREDENTIAL_REQUIRED", CONNECTION_MESSAGES["CREDENTIAL_REQUIRED"], 409)
        if current["model"] == config["model"] and current["recent_check"] and current["check_code"] == "READY":
            return
        self.probe.probe(config)


class ReadConnectionsUseCase:
    def __init__(self, reader: ConnectionReader, availability: ConnectionAvailability):
        self.reader = reader
        self.availability = availability

    def execute(self):
        rows = self.reader.list()
        active = self.availability.runners.active()
        runner = self.availability.runner(active=active)
        runner["models"] = sorted({model for item in active if item["state"] == "ready" for model in item["models"]})
        try:
            self.availability.vault.ensure_available()
            vault_open = True
        except ApplicationError:
            vault_open = False
        for row in rows:
            if row["adapter_type"] == CODEX:
                row["readiness"] = self.availability.runner(row["model"], active)
            elif not vault_open:
                row["readiness"] = readiness("CREDENTIAL_STORE_LOCKED")
            elif row["recent_check"]:
                row["readiness"] = readiness(row["check_code"])
            else:
                row["readiness"] = readiness("CHECK_EXPIRED" if row["checked_at"] else "NOT_CHECKED")
        return {"connections": rows, "runner": runner, "vault": {"available": vault_open}}


class EditConnectionUseCase:
    def __init__(self, reader: ConnectionReader, writer: ConnectionWriter, vault: CredentialVault):
        self.reader = reader
        self.writer = writer
        self.vault = vault

    def save(self, connection_id, command: SaveConnection):
        require_uuid(connection_id)
        if command.expected_revision:
            require_uuid(command.expected_revision)
        value = configure_connection(connection_id, new_id(), command.name, command.adapter_type,
                                     command.model, command.endpoint)
        key = command.key or None
        if key and (command.clear_key or not CREDENTIAL_FORMAT.fullmatch(key)):
            raise ApplicationError("CREDENTIAL_INVALID", "Проверьте формат нового ключа и выбранное действие.")
        if value.adapter_type == CODEX and (key or command.clear_key):
            raise ApplicationError("CREDENTIAL_UNSUPPORTED", "Авторизация Codex выполняется на хосте.")
        if key and any(key in text for text in (value.name, value.model, value.endpoint or "")):
            raise ApplicationError("SECRET_IN_CONTEXT", "Ключ вводится только в поле «Новый ключ».")
        sealed = self.vault.seal(connection_id, key) if key else None
        action = "clear" if command.clear_key else "replace" if sealed else "keep"
        self.writer.save(value, command.expected_revision, action, sealed)
        return self.reader.get(connection_id)

    def delete(self, connection_id, expected_revision):
        require_uuid(connection_id)
        require_uuid(expected_revision)
        self.writer.delete(connection_id, expected_revision)


class CheckConnectionUseCase:
    def __init__(self, reader: ConnectionReader, writer: ConnectionWriter, availability: ConnectionAvailability):
        self.reader = reader
        self.writer = writer
        self.availability = availability

    def execute(self, connection_id):
        row = self.reader.get(connection_id)
        if row["adapter_type"] == CODEX:
            return self.availability.runner(row["model"])
        try:
            self.availability.probe.probe(_snapshot_fields(row))
            code = "READY"
        except ApplicationError as error:
            code = error.code if error.code in CONNECTION_MESSAGES else "EXECUTOR_FAILED"
        self.writer.record_check(connection_id, row["revision_id"], code)
        return readiness(code)


def _snapshot_fields(row):
    connection = Connection(row["connection_id"], row["revision_id"], row["name"],
                            row["adapter_type"], row["model"], row["endpoint"])
    return {**connection.snapshot(), "credential_required": row["credential"]["configured"]}


class FreezeConnectionUseCase:
    def __init__(self, reader: ConnectionReader):
        self.reader = reader

    def execute(self, connection_id):
        return _snapshot_fields(self.reader.get(connection_id))
