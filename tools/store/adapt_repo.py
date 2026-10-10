"""Запись плана адаптации в домен analysis (adapt_plan + adapt_term + adapt_gap).

Сам адаптированный документ резюме здесь не пишется — он сохраняется новой версией в resume.*
(store.resume_repo.save_resume_canonical), а adapt_plan.result_version ссылается на неё.
"""

from __future__ import annotations

from datetime import datetime, timezone

from .client import next_id


def _parse_dt(value):
    if not value:
        return datetime.now(timezone.utc)
    dt = datetime.fromisoformat(value)
    return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)


def fetch_plan_terms(client, plan_id):
    """Термины плана из analysis.adapt_term/adapt_gap для разметки diff (covered/manual, gap_leak).

    Возвращает dict в форме, которую ждёт ядро diff (plan_key_index): channel1_skills/channel2_terms/gap.
    """
    terms = list(client.query(
        "SELECT channel, term FROM analysis.adapt_term WHERE plan_id = {id:UInt64}",
        parameters={"id": plan_id},
    ).named_results())
    gaps = list(client.query(
        "SELECT term FROM analysis.adapt_gap WHERE plan_id = {id:UInt64}",
        parameters={"id": plan_id},
    ).named_results())
    return {
        "channel1_skills": [{"term": t["term"]} for t in terms if t["channel"] == 1],
        "channel2_terms": [{"term": t["term"]} for t in terms if t["channel"] == 2],
        "gap": [{"term": g["term"]} for g in gaps],
    }


def _category_of(rule_id):
    """Категория правила из кода {CODE}-NNN (CR-006 → CR). Формат гарантирован TERM-008."""
    return rule_id.split("-", 1)[0] if "-" in rule_id else rule_id


def save_adapt_plan(client, plan, resume_version, candidate_slug, mode,
                    result_version=None, source_ref=None, applied_rules=None):
    """План (plan.build_plan) → строки analysis.adapt_plan (+ adapt_term, adapt_gap, adapt_plan_rule).

    mode — 'niche' | 'point'. result_version — версия резюме, порождённая адаптацией
    (resume.resume.version_label), если уже сохранена. applied_rules — коды правил rules.rule,
    реально применённых агентом в прогоне (напр. ['KW-002', 'CR-006']); категория выводится из
    префикса кода. Возвращает plan_id.
    """
    plan_id = next_id(client, "analysis.adapt_plan")
    meta = plan["meta"]
    cov = plan["coverage"]
    # Покрытие навыков: niche — взвешенное (skills_pct_weighted), point — доля key_skills (skills_pct).
    skills_pct = cov.get("skills_pct_weighted", cov.get("skills_pct", 0.0))

    client.insert(
        "analysis.adapt_plan",
        [[
            plan_id, resume_version, result_version, candidate_slug, mode, meta.get("fidelity"),
            meta.get("profile"), meta.get("cap"), meta.get("target_role"),
            _parse_dt(meta.get("generated_at")), source_ref,
            skills_pct, cov.get("overall_pct"), cov["skills_covered"], cov["skills_gap"],
            cov["channel2_covered"], cov["gap_total"],
        ]],
        column_names=[
            "id", "resume_version", "result_version", "candidate_slug", "mode", "fidelity",
            "profile", "cap", "target_role", "generated_at", "source_ref",
            "skills_pct_weighted", "overall_pct", "skills_covered", "skills_gap",
            "channel2_covered", "gap_total",
        ],
    )

    # Термины: niche несёт df_pct и source-канал-2; point — поле вакансии в source, df_pct отсутствует.
    term_rows = []
    for i, t in enumerate(plan.get("channel1_skills") or []):
        term_rows.append([plan_id, 1, t["term"], t.get("df_pct"), t.get("raw"),
                          bool(t.get("covered", True)), t.get("source") or t.get("field"), i])
    for i, t in enumerate(plan.get("channel2_terms") or []):
        term_rows.append([plan_id, 2, t["term"], t.get("df_pct"), t.get("raw"),
                          bool(t.get("covered", True)), t.get("source") or t.get("field"), i])
    if term_rows:
        client.insert(
            "analysis.adapt_term", term_rows,
            column_names=["plan_id", "channel", "term", "df_pct", "raw", "covered", "source", "position"],
        )

    gap_rows = [[plan_id, g["term"], g.get("df_pct"), g.get("source") or g.get("field"),
                 g.get("channel"), i]
                for i, g in enumerate(plan.get("gap") or [])]
    if gap_rows:
        client.insert(
            "analysis.adapt_gap", gap_rows,
            column_names=["plan_id", "term", "df_pct", "source", "channel", "position"],
        )

    # Дедуп кодов с сохранением порядка применения: один код — одна строка.
    seen, rule_rows = set(), []
    for rule_id in applied_rules or []:
        code = (rule_id or "").strip()
        if not code or code in seen:
            continue
        seen.add(code)
        rule_rows.append([plan_id, code, _category_of(code), len(rule_rows)])
    if rule_rows:
        client.insert(
            "analysis.adapt_plan_rule", rule_rows,
            column_names=["plan_id", "rule_id", "category_id", "position"],
        )

    return plan_id
