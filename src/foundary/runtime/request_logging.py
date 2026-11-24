"""Корреляция и безопасные события на границе HTTP."""

from time import monotonic

from fastapi import Request
from fastapi.responses import JSONResponse

from foundary.common import new_id
from foundary.runtime_logging import elapsed_ms, log_context, write_event


def error_response(request, status, code, message, *, details=()):
    request.state.runtime_error_code = code
    return JSONResponse(status_code=status, content={
        "code": code, "message": message, "details": details, "retryable": status == 503,
        "correlation_id": request.state.correlation_id,
    })


async def log_api_request(request: Request, call_next):
    started_at = monotonic()
    correlation_id = new_id()
    request.state.correlation_id = correlation_id
    with log_context(correlation_id=correlation_id):
        try:
            response = await call_next(request)
        except Exception:
            response = error_response(
                request, 503, "STORAGE_UNAVAILABLE",
                "Хранилище недоступно. Проверьте локальные сервисы и повторите действие.",
            )
        response.headers["X-Correlation-ID"] = correlation_id
        status = response.status_code
        if status >= 400 or (
            request.url.path.startswith("/api/") and not getattr(request.state, "runtime_quiet", False)
        ):
            route = request.scope.get("route")
            write_event(
                "api.request.completed", level="ERROR" if status >= 500 else "WARNING" if status >= 400 else "INFO",
                outcome="failed" if status >= 400 else "succeeded", http_status=status,
                method=request.method, route=getattr(route, "path", None),
                error_code=getattr(request.state, "runtime_error_code", None), duration_ms=elapsed_ms(started_at),
            )
        return response
