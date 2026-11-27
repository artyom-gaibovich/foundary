"""Один HTTP-вызов OpenAI-compatible Chat Completions без redirect и скрытой подмены."""

import json
from threading import Event
from urllib.error import HTTPError, URLError
from urllib.request import HTTPRedirectHandler, ProxyHandler, Request, build_opener

from foundary.common import ApplicationError, canonical
from foundary.runs.application.executor import StageExecutionError
from foundary.runs.application.model_context import model_system_prompt, run_model
from foundary.runs.domain.connection import provider_endpoint
from foundary.runs.domain.execution import MAX_RESULT_BYTES
from foundary.runs.domain.model_result import invalid_result
from foundary.runtime_logging import provider_call


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


class OpenAIChatProvider:
    def __init__(self, connections, vault, *, timeout=None):
        self.connections = connections
        self.vault = vault
        self.timeout = 120 if timeout is None else timeout
        self.resume_parse_timeout = 300 if timeout is None else timeout
        self.opener = build_opener(ProxyHandler({}), NoRedirect())

    def probe(self, connection):
        text = self._request(connection, "Это локальная проверка готовности.", "Ответь одним словом OK.", min(self.timeout, 12))
        if not text.strip():
            raise invalid_result()

    def execute(self, value, stop: Event):
        connection = json.loads(value.snapshot_json)["executor"]
        try:
            if stop.is_set():
                raise StageExecutionError("EXECUTOR_UNAVAILABLE")
            limit = self.resume_parse_timeout if value.kind == "resume_parse" else self.timeout
            instructions = model_system_prompt(value)
            return run_model(value, stop, lambda prompt, remaining: self._request(
                connection, instructions, prompt, min(limit, max(0.1, remaining)),
            ))
        except ApplicationError as error:
            raise StageExecutionError(error.code) from None

    def generate(self, connection, instructions, prompt):
        return self._request(connection, instructions, prompt, self.timeout)

    def credential_for(self, connection):
        self.vault.ensure_available()
        sealed = self.connections.credential(connection["connection_id"], connection["endpoint"])
        if sealed is None and connection.get("credential_required"):
            raise ApplicationError("CREDENTIAL_REQUIRED", "Введите сохранённый ключ подключения для повтора.", 409)
        return self.vault.open(connection["connection_id"], sealed) if sealed else None

    def _request(self, connection, instructions, prompt, timeout):
        endpoint = provider_endpoint(connection["endpoint"])
        key = self.credential_for(connection)
        if key and key in prompt:
            raise invalid_result()
        payload = {"model": connection["model"], "messages": [{"role": "system", "content": instructions},
                   {"role": "user", "content": prompt}], "stream": False, **connection.get("parameters", {})}
        headers = {"Accept": "application/json", "Content-Type": "application/json"}
        if key:
            headers["Authorization"] = f"Bearer {key}"
        request = Request(endpoint, data=canonical(payload).encode(), headers=headers, method="POST")
        with provider_call("openai-compatible") as exchange:
            return self._read_response(request, timeout, key, exchange)

    def _read_response(self, request, timeout, key, exchange):
        try:
            with self.opener.open(request, timeout=timeout) as response:
                exchange.status = getattr(response, "status", None)
                body = response.read(MAX_RESULT_BYTES + 1)
        except HTTPError as error:
            status = exchange.status = error.code
            error.close()
            if status in {401, 403}:
                raise ApplicationError("PROVIDER_UNAUTHORIZED", "Провайдер отклонил доступ. Проверьте ключ и права модели.", 403) from None
            if status in {404, 405} or 300 <= status < 400:
                raise ApplicationError("PROVIDER_ADDRESS_INVALID", "Проверьте полный адрес API и доступность указанной модели.", 422) from None
            if status == 429:
                raise ApplicationError("EXECUTOR_RATE_LIMIT", "Провайдер ограничил число запросов.", 503) from None
            if status >= 500:
                raise ApplicationError("EXECUTOR_NETWORK", "Провайдер временно недоступен.", 503) from None
            raise ApplicationError("EXECUTOR_FAILED", "Провайдер отклонил запрос. Проверьте модель и протокол.", 422) from None
        except TimeoutError:
            raise ApplicationError("EXECUTOR_TIMEOUT", "Провайдер не ответил за отведённое время.", 503) from None
        except URLError as error:
            if isinstance(error.reason, TimeoutError):
                raise ApplicationError("EXECUTOR_TIMEOUT", "Провайдер не ответил за отведённое время.", 503) from None
            raise ApplicationError("EXECUTOR_NETWORK", "Не удалось связаться с провайдером. Проверьте адрес и сеть.", 503) from None
        except OSError:
            raise ApplicationError("EXECUTOR_NETWORK", "Связь с провайдером прервалась.", 503) from None

        if len(body) > MAX_RESULT_BYTES:
            raise invalid_result()
        try:
            document = json.loads(body)
            content = document["choices"][0]["message"]["content"]
        except (ValueError, RecursionError, KeyError, TypeError, IndexError):
            raise invalid_result() from None
        if not isinstance(content, str) or (key and key in content):
            raise invalid_result()
        # После разбора JSON исключаем ключ и в случае экранирования его символов моделью.
        if key:
            try:
                parsed = json.loads(content.strip().removeprefix("```json").removeprefix("```").removesuffix("```"))
            except (ValueError, RecursionError):
                parsed = None
            if parsed is not None and key in json.dumps(parsed, ensure_ascii=False):
                raise invalid_result()
        return content
