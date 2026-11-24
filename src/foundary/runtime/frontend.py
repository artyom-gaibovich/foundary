"""Раздача собранной админки с политикой безопасности браузера."""

from pathlib import Path
from secrets import token_urlsafe

from fastapi.responses import FileResponse, HTMLResponse, Response

from foundary.common import ApplicationError

_POLICY = (
    "default-src 'self'; script-src 'self'; style-src 'self'{style_nonce}; "
    "img-src 'self' data:; connect-src 'self'; object-src 'none'; "
    "base-uri 'none'; frame-ancestors 'none'"
)
_STYLE_NONCE = "__FOUNDARY_STYLE_NONCE__"


def serve_frontend(root: Path, path: str) -> Response:
    target = (root / path).resolve()
    if not target.is_relative_to(root):
        raise ApplicationError("NOT_FOUND", "Страница не найдена.", 404)
    if path.startswith(("api/", "health/")):
        raise ApplicationError("NOT_FOUND", "Метод не найден.", 404)

    index = root / "index.html"
    if target != index and target.is_file():
        return FileResponse(target, headers={"Content-Security-Policy": _POLICY.format(style_nonce="")})

    nonce = token_urlsafe(24)
    html = index.read_text(encoding="utf-8").replace(_STYLE_NONCE, nonce, 1)
    return HTMLResponse(html, headers={
        "Content-Security-Policy": _POLICY.format(style_nonce=f" 'nonce-{nonce}'"),
        "Cache-Control": "no-store",
    })
