#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Детерминированный движок валидации резюме (категория правил FX + CR-002).

Перенесён из cv-system/tools/review/report.py. Отличия адаптации под foundary:
  * на вход принимает каноническое резюме уже как dict (а не путь к файлу) — читать его
    из БД resume.* умеет слой tools/store/resume_repo;
  * список применённых правил (fx_rules_used) приходит параметром fx_rule_ids — его отдаёт
    домен rules.* (решение «правила из ClickHouse»), а не файл rules/categories/fx.json.

Детерминированная часть FX: универсальные следствия (FX-009), клише (FX-013), декоративные
метрики (FX-008), одинаковый стек между работами (FX-006/010), дубли-ключевики (CR-002).
Семантические проверки (FX-002/004/015/016) — за навыком/LLM: под них оставлены llm_verdict.

Чистый Python 3, без внешних зависимостей.
"""

import re
from datetime import datetime, timezone

TOKEN_RE = re.compile(r"[a-zа-яё0-9+#/.]+", re.IGNORECASE)

# FX-009: универсальные следствия — позитивный итог, приписываемый любой работе.
UNIVERSAL_CONSEQUENCES = [
    "упрост", "снизил риск регресс", "снизило риск регресс", "повысил стабильн",
    "повысило стабильн", "повышал стабильн", "повышало стабильн",
    "быстрее находить проблем", "удобно развива", "снизило количество ручных",
    "снизил количество ручных", "упростило сопровожден", "упрощало поддержк",
    "упрощал поддержк", "улучшало поддерж",
]

# FX-013: универсальные инженерные клише — описание «хорошего backend», а не вклада.
GENERIC_CLICHES = [
    "надёжные backend", "надежные backend", "event-driven", "идемпотентн",
    "observability", "поддерживаемая архитектура", "отказоустойчив",
    "высоконагруж", "производительн", "масштабируем", "чистый код", "best practices",
]

# FX-008: слова методики измерения рядом с метрикой.
METHODOLOGY_WORDS = [
    "explain", "analyze", "benchmark", "bench", "p50", "p95", "p99", "percentile",
    "перцентил", "workload", "baseline", "rss", "heap", "профил", "pprof",
    "нагрузочн", "замер", "инструмент", "до/после", "line coverage", "branch",
]

# Метрика-улучшение: проценты и кратные ускорения возле глаголов улучшения.
PERCENT_RE = re.compile(r"\b\d+([.,]\d+)?\s?%|\bв\s+\d+([.,]\d+)?\s?раз", re.IGNORECASE)
IMPROVE_VERBS = ["снизил", "повысил", "ускорил", "увеличил", "сократил", "уменьшил", "поднял"]

# Известные технологические токены — чтобы отделить специфику от стека.
TECH_TOKENS = {
    "go", "golang", "postgresql", "postgres", "redis", "kafka", "temporal", "grpc",
    "rest", "http", "https", "docker", "kubernetes", "k8s", "gitlab", "ci/cd",
    "prometheus", "grafana", "elk", "elasticsearch", "mongodb", "mysql", "sql",
    "nosql", "rabbitmq", "clickhouse", "linux", "api", "backend", "devops", "helm",
    "chi", "gin", "fiber", "pgx", "s3", "aws", "pprof", "sync.pool", "outbox",
}


def norm(text):
    return (text or "").strip().lower()


def contains_any(text_low, needles):
    return [n for n in needles if n in text_low]


def specificity_score(text, decorative_metric=False):
    """Грубый сигнал предметной специфики: структурные цифры, кавычки-«», перечни в
    скобках, капитализированные не-технические токены. Декоративная метрика-улучшение
    (процент без методики) специфику НЕ повышает — её отдельно штрафует FX-008."""
    score = 0
    if re.search(r"\d", text) and not (decorative_metric and len(re.findall(r"\d+", text)) <= 1):
        score += 1
    if "«" in text or "»" in text or '"' in text:
        score += 1
    if re.search(r"\([^)]{8,}\)", text):
        score += 1
    for m in re.findall(r"\b[A-ZА-ЯЁ][a-zA-Zа-яё\-]{2,}\b", text):
        if m.lower() not in TECH_TOKENS:
            score += 1
            break
    return score


def review_achievement(text):
    low = norm(text)
    has_metric = bool(PERCENT_RE.search(text))
    method_hit = contains_any(low, METHODOLOGY_WORDS)
    uni = contains_any(low, UNIVERSAL_CONSEQUENCES)
    cliche = contains_any(low, GENERIC_CLICHES)
    improve = any(v in low for v in IMPROVE_VERBS)
    decorative_metric = has_metric and improve and not method_hit
    spec = specificity_score(text, decorative_metric=decorative_metric)

    findings = []
    if uni and spec == 0:
        findings.append({"rule": "FX-009", "severity": "weak",
                         "note": "Универсальное следствие без предметной конкретики: " + ", ".join(uni)})
    if has_metric and improve and not method_hit:
        findings.append({"rule": "FX-008", "severity": "weak",
                         "note": "Метрика-улучшение без методики измерения (workload/baseline/инструмент)."})
    if cliche and spec == 0:
        findings.append({"rule": "FX-013", "severity": "weak",
                         "note": "Инженерные клише без конкретного вклада: " + ", ".join(cliche)})

    if spec == 0 and (uni or cliche):
        verdict = "low_depth"
    elif spec >= 2:
        verdict = "specific"
    else:
        verdict = "thin"

    return {
        "quote": text,
        "signals": {
            "specificity": spec,
            "has_metric": has_metric,
            "has_methodology": bool(method_hit),
            "universal_consequence": bool(uni),
            "generic_cliche": bool(cliche),
        },
        "findings": findings,
        "verdict_prelim": verdict,
        "llm_verdict": None,
    }


def jaccard(a, b):
    a, b = set(a), set(b)
    if not a and not b:
        return 1.0
    return len(a & b) / len(a | b) if (a | b) else 0.0


def job_stack(exp):
    """Стек места работы = объединение технологий всех его проектов."""
    stack = []
    for proj in exp.get("projects") or []:
        stack.extend(norm(t) for t in ((proj or {}).get("technologies") or []))
    return stack


def cross_job_similarity(experience):
    stacks = [job_stack(e) for e in experience]
    stacks = [s for s in stacks if s]
    if len(stacks) < 2:
        return 0.0, []
    pairs = []
    for i in range(len(stacks)):
        for j in range(i + 1, len(stacks)):
            pairs.append(round(jaccard(stacks[i], stacks[j]), 2))
    avg = round(sum(pairs) / len(pairs), 2) if pairs else 0.0
    return avg, pairs


# CR-002: группы синонимов-ключевиков; несколько представителей одной группы = дубль.
SYNONYM_GROUPS = [
    {"kafka", "apache kafka"},
    {"rest", "rest api", "api", "http", "https"},
    {"ci/cd", "gitlab ci/cd", "gitlab", "devops"},
    {"observability", "elk", "grafana", "prometheus", "elasticsearch"},
    {"kubernetes", "k8s"},
    {"postgresql", "postgres", "sql"},
    {"go", "golang"},
]


def duplicate_skill_groups(skills):
    prof = [norm(s) for s in (skills.get("professional") or [])]
    groups = []
    for grp in SYNONYM_GROUPS:
        present = sorted({s for s in prof if s in grp})
        if len(present) > 1:
            groups.append(present)
    return groups


def build_report(resume, source_label="", fx_rule_ids=None, log_rule_ids=None):
    """Строит JSON-отчёт валидации по каноническому резюме (dict).

    source_label — метка источника резюме (version_label), кладётся в meta.resume.
    fx_rule_ids — список кодов правил FX из rules.*, попадает в fx_rules_used.
    log_rule_ids — список кодов правил LOG из rules.*, попадает в log_rules_used:
        LOG — семантический (LLM/человек) слой поверх детерминированного движка, его
        вердикт эвристиками не выносится.
    """
    experience = resume.get("experience") or []
    total, hollow, thin = 0, 0, 0
    exp_out = []
    for e in experience:
        projects_out = []
        for proj in e.get("projects") or []:
            proj = proj or {}
            ach = [review_achievement(a) for a in (proj.get("achievements") or [])]
            total += len(ach)
            hollow += sum(1 for a in ach if a["verdict_prelim"] == "low_depth")
            thin += sum(1 for a in ach if a["verdict_prelim"] == "thin")
            projects_out.append({
                "name": proj.get("name"),
                "technologies": proj.get("technologies") or [],
                "achievements": ach,
            })
        exp_out.append({
            "company": e.get("company"),
            "position": e.get("position"),
            "projects": projects_out,
        })

    sim_avg, sim_pairs = cross_job_similarity(experience)
    dup_groups = duplicate_skill_groups(resume.get("skills") or {})

    section_findings = []
    if sim_avg >= 0.6:
        section_findings.append({"rule": "FX-006", "severity": "weak",
                                 "note": f"Почти одинаковый стек между работами (Jaccard avg={sim_avg}); при разных доменах — красный флаг (FX-010)."})
    if dup_groups:
        section_findings.append({"rule": "CR-002", "severity": "soft",
                                 "note": "Дубли-ключевики в навыках: " + "; ".join("/".join(g) for g in dup_groups)})

    hollow_ratio = round(hollow / total, 2) if total else 0.0
    low_depth_ratio = round((hollow + thin) / total, 2) if total else 0.0

    reasons = []
    if hollow_ratio >= 0.4:
        reasons.append(f"доля полых пунктов {int(hollow_ratio*100)}% ≥ 40% (FX-009/FX-013)")
    if low_depth_ratio >= 0.6:
        reasons.append(f"доля пунктов с низкой глубиной {int(low_depth_ratio*100)}% ≥ 60% (FX-002/FX-014)")
    if sim_avg >= 0.6:
        reasons.append("одинаковый стек между работами (FX-006/FX-010)")
    if total == 0:
        reasons.append("нет достижений для оценки")

    if reasons:
        overall = "fail"
    elif hollow_ratio >= 0.2 or low_depth_ratio >= 0.4 or sim_avg >= 0.4 or dup_groups:
        overall = "weak"
    else:
        overall = "pass"

    proceed = overall != "fail"

    return {
        "meta": {
            "resume": source_label,
            "generated_at": datetime.now(timezone.utc).isoformat(),
            "target_role": (resume.get("meta") or {}).get("target_role"),
            "rules": "FX (rules.rule) + CR-002 + LOG",
        },
        "summary": {
            "overall_prelim": overall,
            "achievements_total": total,
            "hollow_achievements": hollow,
            "thin_achievements": thin,
            "hollow_ratio": hollow_ratio,
            "low_depth_ratio": low_depth_ratio,
            "cross_job_similarity_avg": sim_avg,
            "cross_job_similarity_pairs": sim_pairs,
            "duplicate_skill_groups": dup_groups,
        },
        "sections": {
            "skills_and_stack_findings": section_findings,
            "experience": exp_out,
        },
        "gate": {
            "proceed_to_adapt": proceed,
            "reason": ("; ".join(reasons) if reasons
                       else "предварительно достаточно глубины для адаптации; финальный вердикт — за ревью/LLM"),
        },
        "fx_rules_used": sorted(fx_rule_ids or []),
        "log_rules_used": sorted(log_rule_ids or []),
    }
