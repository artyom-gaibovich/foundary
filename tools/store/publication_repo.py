"""Запись плана/отчёта публикации резюме на hh в домен analysis (publication + publication_step).

Пишется детерминированная сборка плана (dry-run); живая отправка через браузер (Playwright) в
foundary-порт не входит и статусы шагов (status/detail) при dry-run не заполняются.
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


def save_publication(client, report, resume_version, candidate_slug, photo_id=None):
    """Отчёт публикации (run_publish) → analysis.publication (+ publication_step). Возвращает id."""
    plan = report.get("plan") or {}
    kind = "create" if report.get("kind") == "create" else "update"
    cov = plan.get("coverage")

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
        step_rows.append([
            publication_id, pos, step, host, path,
            json.dumps(body, ensure_ascii=False) if body is not None else None, None, None,
        ])
    if step_rows:
        client.insert(
            "analysis.publication_step", step_rows,
            column_names=["publication_id", "position", "step", "host", "path", "body_json", "status", "detail"],
        )

    return publication_id
