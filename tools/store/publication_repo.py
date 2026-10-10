"""Запись плана/отчёта публикации резюме на hh в домен analysis (publication + publication_step).

При dry-run пишется детерминированная сборка плана, статусы шагов (status/detail) пустые.
При живом прогоне (`--apply`) те же шаги дополняются фактическим исходом отправки: status
(ok/error/skipped) и detail (ошибка hh или хеш созданного резюме).
"""

from __future__ import annotations

import json
from datetime import datetime, timezone

from .client import next_id


def _steps(plan):
    """Единый список шагов из плана: create-режим — plan['steps']; edit — из plan['blocks']."""
    if plan.get("steps"):
        return [(s.get("name"), s.get("host"), s.get("path"), s.get("body")) for s in plan["steps"]]
    return [(name, None, "PARTIAL", body) for name, body in (plan.get("blocks") or {}).items()]


def _step_outcome(result):
    """Исход шага живого прогона → (status, detail). result: {"_status": int, "body": {...}}.

    hh часто отдаёт ошибку телом при HTTP 200 (`@code=400`), поэтому ошибку читаем из тела,
    а не только из кода ответа. Для шага create в detail кладём хеш созданного резюме.
    """
    if not isinstance(result, dict):
        return None, None
    body = result.get("body")
    if isinstance(body, dict) and body.get("_skipped"):
        return "skipped", str(body.get("_skipped"))[:1000]
    err = None
    code_bad = False
    if isinstance(body, dict):
        err = body.get("errors") or body.get("error")
        code = body.get("@code")
        try:
            code_bad = code is not None and int(code) >= 400
        except (TypeError, ValueError):
            code_bad = False
    status_code = result.get("_status")
    http_bad = status_code is not None and status_code >= 400
    if err or code_bad or http_bad:
        detail = json.dumps(err, ensure_ascii=False)[:1000] if err else f"http={status_code} code={body.get('@code') if isinstance(body, dict) else None}"
        return "error", detail
    detail = f"hash={result['resume_hash']}" if result.get("resume_hash") else None
    return "ok", detail


def save_publication(client, report, resume_version, candidate_slug, photo_id=None):
    """Отчёт публикации (run_publish) → analysis.publication (+ publication_step). Возвращает id."""
    plan = report.get("plan") or {}
    kind = "create" if report.get("kind") == "create" else "update"
    cov = plan.get("coverage")
    results = report.get("apply_results") or {}

    publication_id = next_id(client, "analysis.publication")
    client.insert(
        "analysis.publication",
        [[
            publication_id, resume_version, candidate_slug, datetime.now(timezone.utc),
            report.get("mode"), kind, bool(report.get("publish_visibility")),
            plan.get("resume_hash"), str(photo_id) if photo_id is not None else None,
            json.dumps(cov, ensure_ascii=False) if cov else None,
        ]],
        column_names=[
            "id", "resume_version", "candidate_slug", "generated_at", "run_mode", "kind",
            "visibility", "hh_resume_hash", "photo_id", "coverage_json",
        ],
    )

    step_rows = []
    for pos, (step, host, path, body) in enumerate(_steps(plan)):
        status, detail = _step_outcome(results[step]) if step in results else (None, None)
        step_rows.append([
            publication_id, pos, step, host, path,
            json.dumps(body, ensure_ascii=False) if body is not None else None, status, detail,
        ])
    if step_rows:
        client.insert(
            "analysis.publication_step", step_rows,
            column_names=["publication_id", "position", "step", "host", "path", "body_json", "status", "detail"],
        )

    return publication_id
