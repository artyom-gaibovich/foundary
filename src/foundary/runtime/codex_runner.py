"""Хостовый процесс Codex, изолированный контекст и аренда через loopback HTTP."""

import argparse
from dataclasses import asdict
import json
import os
from pathlib import Path
import shutil
import signal
import subprocess
from tempfile import TemporaryDirectory
from threading import Event, Thread
from time import monotonic
from urllib.error import HTTPError
from urllib.parse import urlsplit
from urllib.request import ProxyHandler, Request, build_opener

from psycopg import OperationalError

from foundary.common import ApplicationError, canonical, new_id
from foundary.runs.application.executor import StageExecutionError
from foundary.runs.application.model_context import model_system_prompt, run_model
from foundary.runs.domain.connection import RUNNER_PULSE_SECONDS, require_model
from foundary.runs.domain.execution import AttemptAuthority, MAX_RESULT_BYTES, POLL, StageLease
from foundary.runs.domain.model_result import SUPPORTED_KINDS
from foundary.runs.infrastructure.model_provider import NoRedirect
from foundary.runs.infrastructure.worker import StageWorker
from foundary.runtime.runner_api import read_runner_token
from foundary.runtime_logging import configure_runtime_logging, provider_event

CHILD_ENVIRONMENT = {"HOME", "USER", "LOGNAME", "PATH", "LANG", "LC_ALL", "LC_CTYPE", "TMPDIR", "CODEX_HOME"}
CODEX_SCHEMA = {
    "type": "object",
    "properties": {"payload_json": {"type": "string"}},
    "required": ["payload_json"],
    "additionalProperties": False,
}
DISABLED_FEATURES = (
    "shell_tool", "unified_exec", "apps", "plugins", "hooks", "browser_use", "computer_use",
    "image_generation", "code_mode", "code_mode_host", "view_image",
)


def child_environment():
    return {key: value for key, value in os.environ.items() if key in CHILD_ENVIRONMENT}


class CodexExecutor:
    def __init__(self, binary):
        self.binary = binary

    def state(self):
        binary = shutil.which(self.binary)
        if not binary:
            return "cli_missing"
        binary = str(Path(binary).resolve())
        try:
            with TemporaryDirectory(prefix="foundary-codex-check-") as root:
                options = {"cwd": root, "env": child_environment(), "stdin": subprocess.DEVNULL,
                           "stdout": subprocess.DEVNULL, "stderr": subprocess.DEVNULL, "timeout": 8}
                login = subprocess.run([binary, "login", "status"], **options)
                if login.returncode:
                    return "unauthorized"
                command = [binary, *self._permissions(binary, root), "sandbox", "--"]
                test = shutil.which("true")
                cat = shutil.which("cat")
                if not test or not cat or subprocess.run([*command, test], **options).returncode:
                    return "isolation_unavailable"
                with TemporaryDirectory(prefix="foundary-codex-marker-") as outside:
                    marker = Path(outside) / "test.txt"
                    marker.write_text("Проверка ограничения на чтение", encoding="utf-8")
                    if subprocess.run([*command, cat, str(marker)], **options).returncode != 1:
                        return "isolation_unavailable"
        except (OSError, subprocess.TimeoutExpired):
            return "isolation_unavailable"
        return "ready"

    def execute(self, value, stop: Event):
        binary = shutil.which(self.binary)
        if not binary:
            raise StageExecutionError("EXECUTOR_UNAVAILABLE")
        binary = str(Path(binary).resolve())
        config = json.loads(value.snapshot_json)["executor"]
        instructions = (model_system_prompt(value) + " Помести сериализованный JSON полезной нагрузки в поле payload_json "
                        "выходной схемы Codex.")
        try:
            return run_model(value, stop, lambda prompt, remaining: self._execute_prompt(
                binary, config["model"], instructions, prompt, stop, remaining,
            ))
        except ApplicationError as error:
            raise StageExecutionError("EXECUTOR_RESPONSE_INVALID") from error

    def _execute_prompt(self, binary, model, instructions, prompt, stop, timeout):
        with TemporaryDirectory(prefix="foundary-codex-") as root:
            path = Path(root)
            schema = path / "schema.json"
            output = path / "response.json"
            schema.write_text(canonical(CODEX_SCHEMA), encoding="utf-8")
            request = path / "context.txt"
            request.write_text(instructions + "\n\n" + prompt, encoding="utf-8")
            with request.open("rb") as material:
                self._invoke(binary, model, path, schema, output, material, stop, timeout)
            try:
                with output.open("rb") as stream:
                    raw = stream.read(MAX_RESULT_BYTES + 1)
                if len(raw) > MAX_RESULT_BYTES:
                    raise StageExecutionError("EXECUTOR_RESPONSE_INVALID")
                document = json.loads(raw)
                if not isinstance(document, dict) or set(document) != {"payload_json"}:
                    raise StageExecutionError("EXECUTOR_RESPONSE_INVALID")
                return document["payload_json"]
            except (OSError, ValueError, RecursionError):
                raise StageExecutionError("EXECUTOR_RESPONSE_INVALID") from None

    @staticmethod
    def _permissions(binary, root):
        filesystem = {":root": "deny", ":minimal": "read", str(Path(root).resolve()): "read", binary: "read"}
        for parent in Path(binary).parents:
            if parent.name == "standalone" and parent.parent.name == "packages":
                filesystem[str(parent)] = "read"
                break
        filesystem[":slash_tmp"] = "deny"
        filesystem[":tmpdir"] = "deny"
        fs = ", ".join(json.dumps(key) + " = " + json.dumps(value) for key, value in filesystem.items())
        profile = '{extends = ":read-only", filesystem = {' + fs + '}, network = {enabled = false}}'
        return ["-c", "permissions.foundary-stage=" + profile, "-c", 'default_permissions="foundary-stage"']

    def _invoke(self, binary, model, root, schema, output, material, stop, timeout):
        flags = [arg for feature in DISABLED_FEATURES for arg in ("-c", f"features.{feature}=false")]
        command = [binary, "-a", "never", *self._permissions(binary, root), "-c", 'web_search="disabled"',
                   "-c", "agents.enabled=false", "-c", "mcp_servers={}", *flags,
                   "exec", "--ignore-user-config", "--ignore-rules", "--ephemeral", "--skip-git-repo-check",
                   "--model", require_model(model), "--output-schema", str(schema), "--output-last-message", str(output), "-"]
        started_at = monotonic()
        try:
            with subprocess.Popen(command, cwd=root, env=child_environment(), stdin=material,
                                  stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True) as process:
                self._wait(process, stop, timeout)
        except OSError:
            provider_event("codex", started_at, error_code="EXECUTOR_UNAVAILABLE")
            raise StageExecutionError("EXECUTOR_UNAVAILABLE") from None
        except StageExecutionError as error:
            provider_event("codex", started_at, error_code=error.code)
            raise
        else:
            provider_event("codex", started_at)

    def _wait(self, process, stop, timeout):
        deadline = monotonic() + timeout
        while process.poll() is None:
            if stop.wait(0.15) or monotonic() >= deadline:
                try:
                    os.killpg(process.pid, signal.SIGTERM)
                    process.wait(timeout=2)
                except subprocess.TimeoutExpired:
                    os.killpg(process.pid, signal.SIGKILL)
                    process.wait()
                except ProcessLookupError:
                    pass
                raise StageExecutionError("EXECUTOR_TIMEOUT")
        if process.returncode:
            code = "RUNNER_UNAUTHORIZED" if self.state() == "unauthorized" else "EXECUTOR_FAILED"
            raise StageExecutionError(code)


class RunnerClient:
    def __init__(self, url, token_file, worker_id):
        parts = urlsplit(url)
        if (parts.scheme != "http" or parts.hostname not in {"localhost", "127.0.0.1", "::1"}
                or parts.username is not None or parts.path not in {"", "/"} or parts.query or parts.fragment):
            raise ApplicationError("RUNNER_ADDRESS_INVALID", "Укажите локальный HTTP-адрес админки (loopback).")
        self.base = url.rstrip("/") + f"/api/runner/{worker_id}"
        self.token_file = token_file
        self.opener = build_opener(ProxyHandler({}), NoRedirect())

    def request(self, method, route, body=None):
        token = read_runner_token(self.token_file)
        request = Request(self.base + route, data=canonical(body).encode() if body is not None else None,
                          headers={"Authorization": f"Bearer {token}", "Content-Type": "application/json"},
                          method=method)
        try:
            with self.opener.open(request, timeout=5) as response:
                return json.loads(response.read(24 * 1024 * 1024))
        except HTTPError as error:
            with error:
                code = json.loads(error.read(4096)).get("code", "RUNNER_REQUEST_FAILED")
            if error.code >= 500 and code != "RUNNER_CHANNEL_DISABLED":
                raise OperationalError("Канал очереди временно недоступен.") from None
            raise ApplicationError(code, "Действие в канале runner отклонено.", error.code) from None
        except (OSError, ValueError):
            raise OperationalError("Канал очереди временно недоступен.") from None

    def claim(self, worker_id, supported_kinds):
        try:
            lease = self.request("POST", "/claim")["lease"]
        except ApplicationError as error:
            if error.code == "RUNNER_NOT_READY":
                return None
            raise
        if lease is not None:
            lease["authority"] = AttemptAuthority(**lease["authority"])
            return StageLease(**lease)

    def recover_expired(self):
        # Истечение аренды обрабатывается в приложении.
        return 0

    def _attempt(self, action, authority, **payload):
        body = asdict(authority)
        del body["worker_id"]
        return self.request("POST", f"/attempt/{action}", {**body, **payload})

    def start(self, authority):
        self._attempt("start", authority)

    def heartbeat(self, authority):
        return self._attempt("heartbeat", authority)["cancel_requested"]

    def complete(self, authority, result_json):
        return self._attempt("complete", authority, result=result_json)["result_id"]

    def fail(self, authority, error_code):
        self._attempt("fail", authority, error_code=error_code)

    def acknowledge_cancel(self, authority):
        self._attempt("cancel", authority)


def run_host(client, worker, executor, models):
    stop = Event()
    ready = Event()

    def pulse():
        while not stop.is_set():
            state = executor.state()
            try:
                client.request("PUT", "/presence", {"state": state, "models": models})
                if state == "ready":
                    ready.set()
                else:
                    ready.clear()
            except (ApplicationError, OperationalError):
                ready.clear()
            stop.wait(RUNNER_PULSE_SECONDS)

    thread = Thread(target=pulse, name="foundary-runner-presence", daemon=True)
    thread.start()
    try:
        while not stop.is_set():
            if ready.is_set():
                try:
                    if worker.run_one():
                        continue
                except (ApplicationError, OperationalError):
                    pass
            stop.wait(POLL)
    except KeyboardInterrupt:
        stop.set()
    finally:
        stop.set()
        thread.join(timeout=14)
        try:
            client.request("DELETE", "/presence")
        except (ApplicationError, OperationalError):
            pass


def main():
    parser = argparse.ArgumentParser(description="Локальный исполнитель этапов Codex")
    parser.add_argument("command", choices=["check", "run"])
    parser.add_argument("--url", default="http://127.0.0.1:11180")
    parser.add_argument("--token-file", default=os.environ.get("FOUNDARY_RUNNER_TOKEN_FILE"))
    parser.add_argument("--codex", default="codex")
    parser.add_argument("--model", action="append", default=[])
    args = parser.parse_args()
    executor = CodexExecutor(args.codex)
    if args.command == "check":
        state = executor.state()
        print(canonical({"state": state}))
        return 0 if state == "ready" else 2
    if not args.model:
        parser.error("Для запуска укажите хотя бы одну модель через --model.")
    try:
        models = tuple(dict.fromkeys(require_model(model) for model in args.model))
        read_runner_token(args.token_file)
        configure_runtime_logging("codex-runner")
        worker_id = new_id()
        client = RunnerClient(args.url, args.token_file, worker_id)
        worker = StageWorker(client, worker_id, dict.fromkeys(SUPPORTED_KINDS, executor))
        run_host(client, worker, executor, models)
    except ApplicationError as error:
        print(canonical({"code": error.code, "message": error.message}))
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
