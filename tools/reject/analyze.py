#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Детерминированное ядро разбора отказа: реконструкция причины и посев гипотез.

Перенесён из cv-system/tools/reject/analyze.py. Отличия адаптации под foundary:
  * build_report принимает каноническое резюме и спрос вакансии как dict (резюме из resume.*,
    вакансия из hh.* через store.vacancy_repo); текст отказа — строкой;
  * сигнал глубины резюме (RJ-007) — опциональный dict review (последний прогон из
    analysis.resume_review), а не путь к файлу.

Переиспользует точечный матчинг plan_point.build_plan. Реализует детерминированную часть RJ
(RJ-002/003/005/006/007); финальное ранжирование и формулировки (RJ-004/009/011/014) — LLM-часть
поверх посева (поля llm_* в каждой гипотезе). Чистый Python 3.
"""

import os
import re
import sys
from datetime import datetime, timezone

HERE = os.path.dirname(os.path.abspath(__file__))
ADAPT_DIR = os.path.join(os.path.dirname(HERE), "adapt")
sys.path.insert(0, ADAPT_DIR)

from plan_point import build_plan as build_point_plan  # noqa: E402

BOILERPLATE_MARKERS = [
    "к сожалению", "спасибо за отклик", "благодарим за отклик", "благодарим за интерес",
    "не готовы предложить", "приняли решение", "большое количество откликов",
    "много откликов", "желаем успех", "желаем удачи", "рассмотрели ваш отклик",
    "рассмотрели ваше резюме", "не подошли", "вы нам не подходите",
]

CONTENT_MARKERS = [
    "не хватает", "недостаточно опыта", "требуется опыт", "нужен опыт",
    "нет опыта", "мало опыта", "не соответствует требован", "не соответствуете требован",
    "отсутствует", "не указан", "ожидали", "ищем более опытн", "ищем кандидата с",
    "нужен уровень", "по стеку", "по технолог", "недостаточно навык", "слаб",
]

EXTERNAL_MARKERS = [
    "вакансия закрыта", "вакансия приостановлен", "остановили выбор на другом",
    "выбрали другого", "внутренн кандидат", "релокац", "переезд", "гео", "виза",
    "по зарплат", "уровень зарплат", "вилк", "не проходите по локац",
]

SENTENCE_SPLIT_RE = re.compile(r"[.!?\n]+")
YEARS_FROM_RE = re.compile(r"от\s+(\d+)", re.IGNORECASE)

HH_EXPERIENCE_MIN = {
    "noexperience": 0, "between1and3": 1, "between3and6": 3, "morethan6": 6,
}


def contains_any(text_low, needles):
    return [n for n in needles if n in text_low]


def classify_rejection(text):
    """RJ-002/RJ-003: класс отказа (content/template/empty) и извлечённая явная причина."""
    raw = (text or "").strip()
    low = raw.lower()
    if not raw:
        return {"class": "empty", "reason_sentences": [], "external_signals": [],
                "content_markers": [], "boilerplate_markers": []}

    content_hits = contains_any(low, CONTENT_MARKERS)
    boiler_hits = contains_any(low, BOILERPLATE_MARKERS)
    external_hits = contains_any(low, EXTERNAL_MARKERS)

    reason_sentences = []
    if content_hits or external_hits:
        for sent in SENTENCE_SPLIT_RE.split(raw):
            s = sent.strip()
            if not s:
                continue
            sl = s.lower()
            if any(m in sl for m in CONTENT_MARKERS) or any(m in sl for m in EXTERNAL_MARKERS):
                reason_sentences.append(s)

    if content_hits or external_hits:
        cls = "content"
    elif boiler_hits:
        cls = "template"
    else:
        cls = "template" if len(raw) < 160 else "content"

    return {"class": cls, "reason_sentences": reason_sentences,
            "external_signals": external_hits, "content_markers": content_hits,
            "boilerplate_markers": boiler_hits}


def _parse_ym(value):
    if not value:
        return None
    m = re.match(r"(\d{4})-(\d{1,2})", str(value))
    if not m:
        return None
    return datetime(int(m.group(1)), int(m.group(2)), 1)


def experience_months(resume):
    """Совокупный стаж по опыту резюме в месяцах (duration_months или период start..end)."""
    total = 0
    now = datetime.now()
    for e in resume.get("experience") or []:
        period = e.get("period") or {}
        dm = period.get("duration_months")
        if isinstance(dm, int) and dm > 0:
            total += dm
            continue
        start = _parse_ym(period.get("start"))
        end_raw = period.get("end")
        end = now if (end_raw in (None, "", "present")) else _parse_ym(end_raw)
        if start and end:
            total += max(0, (end.year - start.year) * 12 + (end.month - start.month))
    return total


def required_min_years(experience_str):
    """Минимально требуемый опыт в годах: код hh (between3And6→3) или строка («От 3 лет»→3)."""
    if not experience_str:
        return None
    key = str(experience_str).strip().lower()
    if key in HH_EXPERIENCE_MIN:
        return HH_EXPERIENCE_MIN[key]
    m = YEARS_FROM_RE.search(experience_str)
    if m:
        return int(m.group(1))
    if "нет опыта" in key or "без опыта" in key:
        return 0
    return None


def confidence_of(score):
    if score >= 80:
        return "high"
    if score >= 50:
        return "medium"
    return "low"


def hypothesis(hid, source, cls, statement, signal, score, fix, terms=None):
    return {
        "id": hid,
        "source": source,
        "class": cls,
        "statement": statement,
        "signal": signal,
        "terms": terms or [],
        "prelim_score": score,
        "confidence_prelim": confidence_of(score),
        "recommended_fix": fix,
        "llm_confidence": None,
        "llm_rank": None,
        "llm_note": None,
    }


def seed_hypotheses(plan, rej, resume):
    """SS-004: посев гипотез из разрывов покрытия, сигнала отказа, грейда и глубины резюме."""
    out = []
    n = 0

    if rej["class"] == "content" and rej["reason_sentences"]:
        for sent in rej["reason_sentences"]:
            n += 1
            is_external = any(m in sent.lower() for m in EXTERNAL_MARKERS)
            out.append(hypothesis(
                f"H{n:02d}",
                "external" if is_external else "rejection_text",
                "external" if is_external else "candidate",
                "Причина названа в тексте отказа" + (" (внешняя)" if is_external else ""),
                sent,
                95 if is_external else 100,
                ("Внешняя причина — правкой резюме не устраняется; учесть при выборе вакансий (RJ-008)."
                 if is_external else "Устранить названную причину; сверить с картой разрывов ниже."),
            ))

    gap = plan.get("gap") or []
    key_gap = [g["term"] for g in gap if g.get("channel") == 1]
    req_gap = [g["term"] for g in gap if g.get("channel") == 2 and g.get("field") == "requirements"]
    nth_gap = [g["term"] for g in gap if g.get("channel") == 2 and g.get("field") == "nice_to_have"]

    if key_gap:
        n += 1
        out.append(hypothesis(
            f"H{n:02d}", "coverage_gap", "candidate",
            "Не покрыты ключевые навыки вакансии (key_skills)",
            f"gap key_skills: {', '.join(key_gap)}",
            min(95, 70 + 3 * len(key_gap)),
            "Отразить в опыте подтверждённые проекты с этими навыками; при реальном опыте — вынести в навыки и текст (канал 2).",
            terms=key_gap,
        ))
    if req_gap:
        n += 1
        out.append(hypothesis(
            f"H{n:02d}", "coverage_gap", "candidate",
            "Не покрыты обязательные требования вакансии (requirements)",
            f"gap requirements: {', '.join(req_gap)}",
            min(90, 55 + 2 * len(req_gap)),
            "Показать в достижениях закрытие этих требований механизмом и результатом.",
            terms=req_gap,
        ))
    if nth_gap:
        n += 1
        out.append(hypothesis(
            f"H{n:02d}", "coverage_gap", "candidate",
            "Не покрыты желательные требования (nice-to-have)",
            f"gap nice_to_have: {', '.join(nth_gap)}",
            min(60, 30 + len(nth_gap)),
            "Добрать при наличии реального опыта; низкий приоритет относительно обязательных.",
            terms=nth_gap,
        ))

    exp_str = (plan.get("meta") or {}).get("vacancy", {}).get("experience")
    req_years = required_min_years(exp_str)
    have_years = round(experience_months(resume) / 12.0, 1)
    if req_years is not None:
        clear_mismatch = have_years + 0.5 < req_years
        if clear_mismatch or req_years >= 3:
            n += 1
            score = 65 if clear_mismatch else 40
            out.append(hypothesis(
                f"H{n:02d}", "experience_gap", "candidate",
                "Возможное несоответствие требуемому опыту/грейду",
                f"вакансия: {exp_str} (мин ~{req_years} г.); в резюме ~{have_years} г.",
                score,
                "Показать релевантный стаж явно (годы, грейд-маркеры) либо таргетировать вакансии под текущий грейд.",
            ))

    review = plan.get("_review")
    if review:
        summary = review.get("summary") or {}
        gate = review.get("gate") or {}
        overall = summary.get("overall_prelim")
        if overall in ("fail", "weak"):
            n += 1
            score = 55 if overall == "fail" else 40
            out.append(hypothesis(
                f"H{n:02d}", "resume_depth", "candidate",
                "Слабая доказательная глубина резюме (правдоподобие)",
                f"валидация: вердикт {overall}, полых {summary.get('hollow_achievements')}/{summary.get('achievements_total')}; {gate.get('reason','')}",
                score,
                "Прогнать resume-review и переписать полые/клишированные пункты с механизмом и результатом (FX).",
            ))

    out.sort(key=lambda h: h["prelim_score"], reverse=True)
    for i, h in enumerate(out, 1):
        h["prelim_rank"] = i
    return out


def build_report(resume, vacancy, rejection_text="", review=None, profile="balance",
                 cap=30, source_label="", rejection_source="inline/none", rj_rule_ids=None):
    """Каноническое резюме + спрос вакансии + текст отказа → отчёт с гипотезами причины.

    rj_rule_ids — коды правил категории RJ, прочитанные из rules.rule (store.rules_repo);
    ложатся в meta.rules, фиксируя реально задействованный набор правил вместо литерала.
    """
    plan = build_point_plan(resume, vacancy, profile=profile, fidelity="honest", cap=cap)
    if review:
        plan["_review"] = review

    rej = classify_rejection(rejection_text)
    hyps = seed_hypotheses(plan, rej, resume)

    rj_codes = ", ".join(rj_rule_ids) if rj_rule_ids else "RJ"
    rules_note = f"{rj_codes} (из rules.rule)"
    if review:
        rules_note += "; сигнал глубины FX/CR — через analysis.resume_review"

    m = plan["meta"]
    return {
        "meta": {
            "generated_at": datetime.now(timezone.utc).isoformat(),
            "mode": "rejection",
            "resume": source_label,
            "rejection_source": rejection_source,
            "review": "analysis.resume_review" if review else None,
            "target_role": m.get("target_role"),
            "vacancy": m.get("vacancy"),
            "rules": rules_note,
        },
        "rejection": {
            "class": rej["class"],
            "reason_sentences": rej["reason_sentences"],
            "external_signals": rej["external_signals"],
            "content_markers": rej["content_markers"],
            "boilerplate_markers": rej["boilerplate_markers"],
            "carries_cause": rej["class"] == "content",
        },
        "coverage": plan["coverage"],
        "vacancy_demand": plan["vacancy_demand"],
        "gap": plan["gap"],
        "hypotheses": hyps,
        "gate": {
            "reconstructed": rej["class"] != "content",
            "note": ("Причина реконструирована по разрывам и правилам — текст отказа "
                     "не несёт причины (RJ-003); уверенность гипотез снижена (RJ-002/014)."
                     if rej["class"] != "content"
                     else "В тексте отказа есть явная причина — она ведущая; матчинг уточняет и детализирует (RJ-002)."),
        },
    }
