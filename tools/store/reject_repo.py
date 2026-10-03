"""Запись разбора отказа в домен analysis (reject_analysis + hypothesis/gap/signal)."""

from __future__ import annotations

import json
from datetime import datetime, timezone

from .client import next_id

# Какие списки rejection → какой kind сигнала (analysis.reject_signal.kind).
_SIGNAL_KINDS = [
    ("reason_sentences", "reason"),
    ("external_signals", "external"),
    ("content_markers", "content"),
    ("boilerplate_markers", "boilerplate"),
]


def _parse_dt(value):
    if not value:
        return datetime.now(timezone.utc)
    dt = datetime.fromisoformat(value)
    return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)


def save_reject_analysis(client, report, resume_version, candidate_slug):
    """Отчёт движка (reject.analyze.build_report) → analysis.reject_analysis (+дети).

    Возвращает reject_id.
    """
    reject_id = next_id(client, "analysis.reject_analysis")
    meta = report["meta"]
    vac = meta.get("vacancy") or {}
    rej = report["rejection"]
    cov = report["coverage"]
    gate = report["gate"]

    client.insert(
        "analysis.reject_analysis",
        [[
            reject_id, resume_version, candidate_slug, vac.get("vacancy_id"), vac.get("title"),
            vac.get("employer"), meta.get("target_role"), _parse_dt(meta.get("generated_at")),
            meta.get("mode"), meta.get("rejection_source"), rej.get("class"),
            bool(rej.get("carries_cause")), cov.get("skills_pct"), cov.get("overall_pct"),
            cov["skills_covered"], cov["skills_gap"], cov["channel2_covered"], cov["gap_total"],
            bool(gate.get("reconstructed")), gate.get("note"),
        ]],
        column_names=[
            "id", "resume_version", "candidate_slug", "vacancy_id", "vacancy_title", "employer",
            "target_role", "generated_at", "mode", "rejection_source", "rejection_class",
            "carries_cause", "skills_pct", "overall_pct", "skills_covered", "skills_gap",
            "channel2_covered", "gap_total", "gate_reconstructed", "gate_note",
        ],
    )

    hyp_rows = []
    for h in report.get("hypotheses") or []:
        hyp_rows.append([
            reject_id, h["id"], h.get("source"), h.get("class"), h["statement"], h.get("signal"),
            json.dumps(h.get("terms") or [], ensure_ascii=False), h["prelim_score"],
            h.get("confidence_prelim"), h.get("recommended_fix"), h.get("llm_confidence"),
            h.get("llm_rank"), h.get("llm_note"), h["prelim_rank"],
        ])
    if hyp_rows:
        client.insert(
            "analysis.reject_hypothesis", hyp_rows,
            column_names=[
                "reject_id", "hyp_id", "source", "class", "statement", "signal", "terms_json",
                "prelim_score", "confidence_prelim", "recommended_fix", "llm_confidence",
                "llm_rank", "llm_note", "prelim_rank",
            ],
        )

    gap_rows = [[reject_id, g["term"], g.get("df_pct"), g.get("source") or g.get("field"), i]
                for i, g in enumerate(report.get("gap") or [])]
    if gap_rows:
        client.insert(
            "analysis.reject_gap", gap_rows,
            column_names=["reject_id", "term", "df_pct", "source", "position"],
        )

    sig_rows = []
    for key, kind in _SIGNAL_KINDS:
        for i, text in enumerate(report["rejection"].get(key) or []):
            sig_rows.append([reject_id, kind, text, i])
    if sig_rows:
        client.insert(
            "analysis.reject_signal", sig_rows,
            column_names=["reject_id", "kind", "text", "position"],
        )

    return reject_id
