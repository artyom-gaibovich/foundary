"""Структурированные технические события и контекст исполнения."""

from collections.abc import Mapping
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass
from datetime import datetime, timezone
import json
import logging
import os
import re
from time import monotonic, time_ns
from uuid import UUID

from foundary.common import ApplicationError


LOGGER = logging.getLogger("foundary.runtime.events")
SERVICES = {"api", "worker", "codex-runner"}
LEVELS = {"INFO": logging.INFO, "WARNING": logging.WARNING, "ERROR": logging.ERROR}
EVENT_OUTCOMES = {
    "api.request.completed": {"succeeded", "failed"},
    "operation.queued": {"queued"},
    "operation.cancel.requested": {"cancel_requested"},
    "operation.waiting_decision": {"waiting_decision"},
    "operation.maintenance.failed": {"failed"},
    "operation.attempt.started": {"started"},
    "provider.request.completed": {"succeeded", "failed"},
    "operation.attempt.completed": {"succeeded", "cancelled", "failed", "expired"},
    "operation.retry.scheduled": {"scheduled"},
    "operation.completed": {"succeeded", "cancelled", "failed"},
}
IDENTIFIERS = ("correlation_id", "request_correlation_id", "run_id", "operation_id", "stage_id", "attempt_id")
METHODS = {"GET", "POST", "PUT", "PATCH", "DELETE", "HEAD", "OPTIONS", "TRACE"}
PROVIDERS = {"openai-compatible", "hh", "codex", "web-push"}
CODE = re.compile(r"[A-Z][A-Z0-9_]{1,79}")
ROUTE = re.compile(r"/[a-zA-Z0-9_/{}:.-]{0,199}")
STAGE = re.compile(r"[a-z][a-z0-9_]{0,79}")
CONTEXT: ContextVar[Mapping] = ContextVar("runtime_log_context", default={})
SERVICE = "api"


@contextmanager
def log_context(**fields):
    token = CONTEXT.set({**CONTEXT.get(), **fields})
    try:
        yield
    finally:
        CONTEXT.reset(token)


def elapsed_ms(started_at):
    return round((monotonic() - started_at) * 1000)


def current_correlation_id():
    return CONTEXT.get().get("correlation_id")


def _safe_fields(fields):
    values = {}
    for name in IDENTIFIERS:
        value = fields.get(name)
        if isinstance(value, (UUID, str)):
            try:
                values[name] = str(UUID(str(value)))
            except ValueError:
                pass
    for name, minimum, maximum in (("duration_ms", 0, 2**63 - 1), ("attempt_number", 1, 2**31 - 1),
                                   ("http_status", 100, 599)):
        value = fields.get(name)
        if type(value) is int and minimum <= value <= maximum:
            values[name] = value
    for name, allowed in (("method", METHODS), ("provider", PROVIDERS)):
        value = fields.get(name)
        if isinstance(value, str) and value in allowed:
            values[name] = value
    for name, pattern in (("error_code", CODE), ("route", ROUTE), ("stage", STAGE)):
        value = fields.get(name)
        if isinstance(value, str) and pattern.fullmatch(value):
            values[name] = value
    return values


def write_event(event, *, level, outcome, **fields):
    if outcome not in EVENT_OUTCOMES.get(event, ()) or level not in LEVELS:
        return
    timestamp_ns = time_ns()
    seconds, nanoseconds = divmod(timestamp_ns, 1_000_000_000)
    timestamp = datetime.fromtimestamp(seconds, timezone.utc).replace(microsecond=nanoseconds // 1000)
    data = {
        "timestamp": timestamp.isoformat(timespec="milliseconds").replace("+00:00", "Z"),
        "service": SERVICE,
        "event": event,
        "level": level,
        "outcome": outcome,
        **_safe_fields({**CONTEXT.get(), **fields}),
    }
    LOGGER.log(LEVELS[level], event, extra={"runtime_event": data, "runtime_timestamp_ns": timestamp_ns})


def provider_event(provider, started_at, *, status=None, error_code=None):
    write_event(
        "provider.request.completed",
        level="WARNING" if error_code else "INFO",
        outcome="failed" if error_code else "succeeded",
        provider=provider,
        duration_ms=elapsed_ms(started_at),
        http_status=status,
        error_code=error_code,
    )


@dataclass
class ProviderExchange:
    status: int | None = None
    error_code: str | None = None


@contextmanager
def provider_call(provider):
    started_at = monotonic()
    exchange = ProviderExchange()
    try:
        yield exchange
    except ApplicationError as error:
        exchange.error_code = error.code
        raise
    except Exception:
        exchange.error_code = "EXECUTOR_FAILED"
        raise
    finally:
        provider_event(provider, started_at, status=exchange.status, error_code=exchange.error_code)


class JsonEventFormatter(logging.Formatter):
    def format(self, record):
        return json.dumps(record.runtime_event, ensure_ascii=False, separators=(",", ":"))


def configure_runtime_logging(service):
    global SERVICE
    if service not in SERVICES:
        raise ValueError("Неизвестная служба логирования.")
    SERVICE = service
    if LOGGER.handlers:
        return
    handler = logging.StreamHandler()
    handler.setFormatter(JsonEventFormatter())
    handler.addFilter(lambda record: hasattr(record, "runtime_event"))
    LOGGER.addHandler(handler)
    if url := os.environ.get("FOUNDARY_LOKI_PUSH_URL"):
        from foundary.runtime_logging_loki import LokiHandler

        delivery = LokiHandler(url, service)
        delivery.setFormatter(handler.formatter)
        delivery.addFilter(lambda record: hasattr(record, "runtime_event"))
        LOGGER.addHandler(delivery)
    LOGGER.setLevel(logging.INFO)
    LOGGER.propagate = False
