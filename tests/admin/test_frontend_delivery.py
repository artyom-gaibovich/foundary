"""Проверка политики безопасности на маршрутах собранной админки."""

import re
from types import SimpleNamespace

from fastapi.testclient import TestClient

from foundary.runtime.api import create_app


def test_frontend_document_uses_fresh_style_nonce(tmp_path):
    template = '<meta name="foundary-style-nonce" nonce="__FOUNDARY_STYLE_NONCE__">'
    (tmp_path / "index.html").write_text(template, encoding="utf-8")
    (tmp_path / "app.css").write_text("body { color: white; }", encoding="utf-8")
    app = create_app(
        SimpleNamespace(resume_import=SimpleNamespace(exports=None)),
        readiness=lambda: None, storage_status=dict, static_dir=tmp_path,
    )

    with TestClient(app) as client:
        nonces = set()
        for path in ("/", "/operations", "/index.html"):
            result = client.get(path)
            assert result.status_code == 200
            assert result.headers["cache-control"] == "no-store"
            policy = result.headers["content-security-policy"]
            assert "script-src 'self';" in policy
            assert "'unsafe-inline'" not in policy
            match = re.search(r"style-src 'self' 'nonce-([A-Za-z0-9_-]+)';", policy)
            assert match is not None
            nonce = match[1]
            assert result.text == template.replace("__FOUNDARY_STYLE_NONCE__", nonce)
            assert nonce not in nonces
            nonces.add(nonce)

        css = client.get("/app.css")
        assert css.status_code == 200
        assert css.text == "body { color: white; }"
        assert "style-src 'self';" in css.headers["content-security-policy"]
        assert client.get("/api/missing").status_code == 404
