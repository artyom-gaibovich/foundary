"""Конфигурация подключения и безопасная проекция для неизменяемого снимка."""

from dataclasses import dataclass, field
import re
from typing import Protocol
from urllib.parse import urlsplit

from foundary.common import ApplicationError

PROVIDER = "openai_compatible_chat"
CODEX = "codex_host_runner"
MODEL_NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9._:/-]{0,159}")
RUNNER_STATES = {"ready", "cli_missing", "unauthorized", "isolation_unavailable"}
RUNNER_TTL_SECONDS = 50
RUNNER_PULSE_SECONDS = 15
LOCAL_PROVIDER_HOSTS = {"localhost", "127.0.0.1", "::1", "host.docker.internal"}


def require_model(model):
    if not MODEL_NAME.fullmatch(model):
        raise ApplicationError("MODEL_INVALID", "Укажите идентификатор модели без пробелов и служебных символов.")
    return model


def provider_endpoint(value):
    try:
        if not value or any(c.isspace() or ord(c) < 32 or c == "\\" for c in value):
            raise ValueError
        address = urlsplit(value)
        host = address.hostname
        if (address.scheme not in {"https", "http"} or not host or address.port == 0
                or address.username is not None or address.password is not None or "?" in value
                or "#" in value or "%" in address.netloc or not address.path.endswith("/chat/completions")):
            raise ValueError
    except ValueError:
        raise ApplicationError(
            "PROVIDER_ADDRESS_INVALID", "Укажите полный адрес /chat/completions без ключа и параметров запроса."
        ) from None
    if address.scheme == "http" and host not in LOCAL_PROVIDER_HOSTS:
        raise ApplicationError("PROVIDER_ADDRESS_INVALID", "Для внешнего адреса API требуется HTTPS.")
    return value


@dataclass(frozen=True)
class Connection:
    connection_id: str
    revision_id: str
    name: str
    adapter_type: str
    model: str
    endpoint: str | None

    def snapshot(self):
        return {"kind": "codex" if self.adapter_type == CODEX else "provider",
                "adapter_type": self.adapter_type, "connection_id": self.connection_id,
                "revision_id": self.revision_id, "model": self.model, "endpoint": self.endpoint,
                "parameters": {}}


def configure_connection(connection_id, revision_id, name, adapter_type, model, endpoint):
    name = name.strip()
    if not name or len(name) > 140:
        raise ApplicationError("CONNECTION_NAME_INVALID", "Укажите название подключения до 140 символов.")
    model = require_model(model.strip())
    if adapter_type == PROVIDER:
        endpoint = provider_endpoint(endpoint.strip() if endpoint else None)
    elif adapter_type == CODEX:
        if endpoint:
            raise ApplicationError("RUNNER_ADDRESS_INVALID", "Для Codex runner адрес настраивается на хосте.")
        endpoint = None
    else:
        raise ApplicationError("ADAPTER_UNSUPPORTED", "Тип подключения не поддерживается.")
    return Connection(connection_id, revision_id, name, adapter_type, model, endpoint)


@dataclass(frozen=True)
class SealedCredential:
    revision: str
    nonce: bytes = field(repr=False)
    ciphertext: bytes = field(repr=False)
    mask: str = field(repr=False)


class ConnectionWriter(Protocol):
    def save(self, value: Connection, expected_revision: str | None,
             credential_action: str, sealed: SealedCredential | None) -> None: ...
    def delete(self, connection_id: str, expected_revision: str) -> None: ...
    def record_check(self, connection_id: str, revision_id: str, code: str) -> None: ...
