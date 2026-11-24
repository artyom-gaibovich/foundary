"""Публикация технических событий только после коммита очереди."""

from contextlib import contextmanager
from contextvars import ContextVar

from foundary.runs.domain.model_result import SUPPORTED_KINDS
from foundary.runtime_logging import current_correlation_id, write_event


EVENTS = ContextVar("execution_events")


@contextmanager
def execution_transaction(db):
    parent_events = EVENTS.get(None)
    events = []
    token = EVENTS.set(events)
    try:
        with db.connection(write=True) as conn:
            yield conn
    finally:
        EVENTS.reset(token)
    if parent_events is not None:
        parent_events.extend(events)
    else:
        for event, fields in events:
            write_event(event, **fields)


def operation_event(event, level, outcome, op, stage=None, attempt=None, *, error_code=None, now=None,
                    from_request=False):
    correlation_id = op.get("correlation_id") or op["operation_id"]
    fields = {
        "level": level,
        "outcome": outcome,
        "correlation_id": correlation_id,
        "operation_id": op["operation_id"],
        "run_id": op["snapshot_id"],
        "error_code": error_code,
    }
    if from_request:
        request_id = current_correlation_id()
        if request_id and request_id != str(correlation_id):
            fields["request_correlation_id"] = request_id
    if stage:
        fields["stage_id"] = stage["stage_id"]
        if stage["kind"] in SUPPORTED_KINDS:
            fields["stage"] = stage["kind"]
    if attempt:
        fields.update(attempt_id=attempt["attempt_id"], attempt_number=attempt["number"])
        if now is not None and attempt["started_at"] is not None:
            fields["duration_ms"] = round((now - attempt["started_at"]).total_seconds() * 1000)
    EVENTS.get().append((event, fields))
