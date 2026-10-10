"""Запись артефакта валидации резюме в домен analysis и чтение правил FX из домена rules.

Писатель контракта analysis.resume_review (+дети). id присваивается как max(id)+1 (client.next_id).
"""

from __future__ import annotations

from datetime import datetime, timezone

from .client import next_id

FX_CATEGORY = "FX"
LOG_CATEGORY = "LOG"


def fetch_fx_rule_ids(client):
    """Коды правил категории FX из rules.rule (решение «правила из ClickHouse»)."""
    res = client.query(
        "SELECT id FROM rules.rule WHERE category_id = {c:String} ORDER BY id",
        parameters={"c": FX_CATEGORY},
    )
    return [row[0] for row in res.result_rows]


def fetch_log_rule_ids(client):
    """Коды правил категории LOG из rules.rule — семантический слой гейта review."""
    res = client.query(
        "SELECT id FROM rules.rule WHERE category_id = {c:String} ORDER BY id",
        parameters={"c": LOG_CATEGORY},
    )
    return [row[0] for row in res.result_rows]


def fetch_latest_review(client, resume_version):
    """Последний прогон валидации версии резюме как сигнал глубины (RJ-007), или None.

    Возвращает усечённый dict в форме report (summary + gate), который ждёт движок reject.
    """
    rows = list(client.query(
        "SELECT overall_prelim, hollow_achievements, achievements_total, gate_reason "
        "FROM analysis.resume_review WHERE resume_version = {v:String} "
        "ORDER BY generated_at DESC LIMIT 1",
        parameters={"v": resume_version},
    ).named_results())
    if not rows:
        return None
    r = rows[0]
    return {
        "summary": {
            "overall_prelim": r["overall_prelim"],
            "hollow_achievements": r["hollow_achievements"],
            "achievements_total": r["achievements_total"],
        },
        "gate": {"reason": r["gate_reason"]},
    }


def _parse_dt(value):
    """ISO-строку момента → aware datetime (UTC). None → now(UTC)."""
    if not value:
        return datetime.now(timezone.utc)
    dt = datetime.fromisoformat(value)
    return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)


def save_review(client, report, resume_version, candidate_slug):
    """Отчёт движка (report.build_report) → строки analysis.resume_review и дочерних таблиц.

    Возвращает присвоенный review_id.
    """
    review_id = next_id(client, "analysis.resume_review")
    meta = report["meta"]
    s = report["summary"]
    g = report["gate"]

    client.insert(
        "analysis.resume_review",
        [[
            review_id, resume_version, candidate_slug, meta.get("target_role"), meta.get("rules"),
            _parse_dt(meta.get("generated_at")), s.get("overall_prelim"),
            s["achievements_total"], s["hollow_achievements"], s["thin_achievements"],
            s["hollow_ratio"], s["low_depth_ratio"], s["cross_job_similarity_avg"],
            bool(g["proceed_to_adapt"]), g.get("reason"),
        ]],
        column_names=[
            "id", "resume_version", "candidate_slug", "target_role", "rules",
            "generated_at", "overall_prelim", "achievements_total", "hollow_achievements",
            "thin_achievements", "hollow_ratio", "low_depth_ratio", "cross_job_similarity_avg",
            "gate_proceed", "gate_reason",
        ],
    )

    ach_rows = []
    for ei, e in enumerate(report["sections"]["experience"]):
        for pi, p in enumerate(e.get("projects") or []):
            for ai, a in enumerate(p.get("achievements") or []):
                sig = a["signals"]
                ach_rows.append([
                    review_id, ei, e.get("company"), pi, p.get("name"), ai, a["quote"],
                    sig["specificity"], bool(sig["has_metric"]), bool(sig["has_methodology"]),
                    bool(sig["universal_consequence"]), bool(sig["generic_cliche"]),
                    a["verdict_prelim"], a.get("llm_verdict"),
                ])
    if ach_rows:
        client.insert(
            "analysis.review_achievement", ach_rows,
            column_names=[
                "review_id", "experience_position", "company", "project_position", "project_name",
                "position", "quote", "specificity", "has_metric", "has_methodology",
                "universal_consequence", "generic_cliche", "verdict_prelim", "llm_verdict",
            ],
        )

    find_rows = []
    for pos, f in enumerate(report["sections"].get("skills_and_stack_findings") or []):
        find_rows.append([review_id, "skills_and_stack_findings", f.get("rule"), f.get("severity"), f.get("note"), pos])
    if find_rows:
        client.insert(
            "analysis.review_finding", find_rows,
            column_names=["review_id", "section", "rule", "severity", "text", "position"],
        )

    pair_rows = [[review_id, i, float(v)] for i, v in enumerate(s.get("cross_job_similarity_pairs") or [])]
    if pair_rows:
        client.insert(
            "analysis.review_cross_job_pair", pair_rows,
            column_names=["review_id", "position", "similarity"],
        )

    dup_rows = []
    for gi, grp in enumerate(s.get("duplicate_skill_groups") or []):
        for pi, skill in enumerate(grp):
            dup_rows.append([review_id, gi, skill, pi])
    if dup_rows:
        client.insert(
            "analysis.review_duplicate_skill_group", dup_rows,
            column_names=["review_id", "group_no", "skill", "position"],
        )

    return review_id
