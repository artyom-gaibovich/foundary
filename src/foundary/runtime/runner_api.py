"""Локальный канал очереди Codex runner с отдельным токеном."""

from dataclasses import asdict
from hmac import compare_digest
import os
from pathlib import Path
import re
import stat
from typing import Literal
from uuid import UUID

from fastapi import APIRouter, Depends, Request
from pydantic import BaseModel, ConfigDict, Field

from foundary.common import ApplicationError
from foundary.runs.application.executor import result_error_code
from foundary.runs.domain.connection import require_model
from foundary.runs.domain.execution import AttemptAuthority, ERROR_MESSAGES, MAX_RESULT_BYTES
from foundary.runs.domain.model_result import SUPPORTED_KINDS

TOKEN_PATTERN = re.compile(rb"[a-zA-Z0-9_-]{40,128}")


def read_runner_token(path):
    if not path:
        raise ApplicationError("RUNNER_CHANNEL_DISABLED", "Локальный канал runner не настроен.", 503)
    try:
        fd = os.open(Path(path), os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
        with os.fdopen(fd, "rb") as stream:
            mode = os.fstat(stream.fileno()).st_mode
            if not stat.S_ISREG(mode) or stat.S_IMODE(mode) != 0o600:
                raise OSError
            secret = stream.read(130).strip()
    except OSError:
        raise ApplicationError("RUNNER_CHANNEL_DISABLED", "Локальный канал runner не настроен.", 503) from None
    if not TOKEN_PATTERN.fullmatch(secret):
        raise ApplicationError("RUNNER_CHANNEL_DISABLED", "Локальный канал runner не настроен.", 503)
    return secret.decode("ascii")


class PresenceBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    state: Literal["ready", "cli_missing", "unauthorized", "isolation_unavailable"]
    models: list[str] = Field(min_length=1, max_length=20)


class AuthorityBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    operation_id: UUID
    stage_id: UUID
    attempt_id: UUID
    lease_token: UUID
    fencing_counter: int = Field(ge=1)
    result: str | None = Field(default=None, max_length=MAX_RESULT_BYTES)
    error_code: str | None = Field(default=None, max_length=100)


def runner_routes(services, token_file):
    def authenticate(request: Request):
        secret = read_runner_token(token_file)
        supplied = request.headers.get("authorization", "")
        if not compare_digest(supplied.encode(), f"Bearer {secret}".encode()):
            raise ApplicationError("RUNNER_CHANNEL_UNAUTHORIZED", "Доступ к каналу runner отклонён.", 401)

    router = APIRouter(prefix="/api/runner", dependencies=[Depends(authenticate)], include_in_schema=False)

    @router.put("/{worker_id}/presence")
    def pulse(worker_id: UUID, body: PresenceBody):
        models = tuple(require_model(model) for model in body.models)
        services.runner_writer.pulse(str(worker_id), body.state, models)
        return {"ok": True}

    @router.delete("/{worker_id}/presence")
    def unregister(worker_id: UUID):
        services.runner_writer.unregister(str(worker_id))
        return {"ok": True}

    @router.post("/{worker_id}/claim")
    def claim(worker_id: UUID, request: Request):
        worker = next((item for item in services.runner_presence.active() if item["worker_id"] == worker_id), None)
        if not worker or worker["state"] != "ready":
            raise ApplicationError("RUNNER_NOT_READY", "Runner должен подтвердить готовность.", 409)
        lease = services.runner_queue.claim(str(worker_id), SUPPORTED_KINDS, worker["models"])
        request.state.runtime_quiet = lease is None
        return {"lease": asdict(lease) if lease else None}

    @router.post("/{worker_id}/attempt/{action}")
    def attempt(worker_id: UUID, action: Literal["start", "heartbeat", "complete", "fail", "cancel"], body: AuthorityBody):
        authority = AttemptAuthority(str(body.operation_id), str(body.stage_id), str(body.attempt_id),
                                     str(worker_id), str(body.lease_token), body.fencing_counter)
        queue = services.runner_queue
        if action == "heartbeat":
            return {"cancel_requested": queue.heartbeat(authority)}
        if action == "complete" and body.result is not None:
            try:
                return {"result_id": queue.complete(authority, body.result)}
            except ApplicationError as error:
                code = result_error_code(error)
                if code == error.code:
                    raise
                raise ApplicationError(code, ERROR_MESSAGES[code], error.status) from None
        if action == "start":
            queue.start(authority)
        elif action == "fail" and body.error_code:
            queue.fail(authority, body.error_code)
        elif action == "cancel":
            queue.acknowledge_cancel(authority)
        else:
            raise ApplicationError("RUNNER_REQUEST_INVALID", "Проверьте данные действия runner.")
        return {"ok": True}

    return router
