"""Стабильное представление неизменяемых значений и ошибки контрактов."""

from dataclasses import dataclass
import hashlib
import json
from uuid import UUID, uuid4


class ApplicationError(Exception):
    def __init__(self, code: str, message: str, status: int = 422, *, details: tuple[dict, ...] = ()):
        self.code, self.message, self.status = code, message, status
        self.details = details
        super().__init__(message)


def canonical(value) -> str:
    try:
        return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False)
    except (TypeError, ValueError):
        raise ApplicationError("DOCUMENT_INVALID", "Содержание должно быть конечным JSON без неподдержанных значений.") from None


def checksum(value) -> str:
    return hashlib.sha256(canonical(value).encode()).hexdigest()


def new_id() -> str:
    return str(uuid4())


def view_json(value) -> str:
    """Неизменяемая сериализованная модель чтения с датами и UUID."""
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False, default=str)


def require_uuid(value: str) -> None:
    try:
        parsed = UUID(value)
        if parsed.version != 4 or str(parsed) != value:
            raise ValueError()
    except (ValueError, TypeError, AttributeError):
        raise ApplicationError("IDENTITY_INVALID", "Требуется UUIDv4 приложения.") from None


@dataclass(frozen=True)
class Audit:
    actor: str
    reason: str

    def __post_init__(self):
        if not self.actor.strip() or not self.reason.strip():
            raise ApplicationError("AUDIT_REQUIRED", "Укажите автора и причину изменения.")
