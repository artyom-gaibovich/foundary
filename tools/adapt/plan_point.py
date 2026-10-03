#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Детерминированное ядро точечной адаптации: план под одну конкретную вакансию.

Перенесён из cv-system/tools/adapt/plan_point.py. Отличия адаптации под foundary:
  * build_plan принимает каноническое резюме и спрос вакансии как dict (а не пути к файлам);
    спрос вакансии собирает из hh.* слой store.vacancy_repo (форма повторяет строку CSV Prospector);
  * ошибки входа (пустая вакансия, A4) — ValueError, а не выход процесса (это библиотека).

Реализует UC-002: приоритет задаёт поле вакансии (key_skills/requirements/nice_to_have —
обязательные, responsibilities — значимый), а не df_pct по пулу. Судьба gap — политикой fidelity
(honest — только показ; augment — кандидаты на добор; overreach — инжект сверх опыта). Синонимы,
стоп-слова и доменный словарь переиспользуются из общего ядра plan.py. Чистый Python 3.
"""

import os
import sys
from datetime import datetime, timezone

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

from plan import (  # noqa: E402
    load_lexicon,
    canonicalize,
    tokenize,
    normalize,
    resume_evidence,
    is_covered,
    cap_for_profile,
    LANG_RE,
    PROFILES,
)

FIDELITIES = {"honest", "augment", "overreach"}

FIELD_PRIORITY = {
    "key_skills": 4,
    "requirements": 3,
    "nice_to_have": 2,
    "responsibilities": 1,
}


def split_list_field(value):
    """key_skills — список через запятую."""
    return [p.strip() for p in (value or "").split(",") if p.strip()]


def split_lines_field(value):
    """requirements/responsibilities/nice_to_have — построчные формулировки."""
    return [ln.strip() for ln in (value or "").splitlines() if ln.strip()]


def collect_key_skills(raw_skills, synonyms, stopwords):
    """Канал 1: явные хард-скиллы вакансии. Канонизация + дедуп, отсев стоп-слов и языков."""
    best = {}
    for name in raw_skills:
        n = normalize(name)
        if not n or n in stopwords or LANG_RE.search(n):
            continue
        toks = tokenize(n)
        if toks and all(t in stopwords for t in toks):
            continue
        canon = canonicalize(n, synonyms)
        best.setdefault(canon, {"term": canon, "field": "key_skills", "raw": n})
    return list(best.values())


def collect_field_terms(phrases, field, synonyms, stopwords, whitelist):
    """Канал 2: из построчных формулировок вынимаем whitelisted-токены как термины требований."""
    out = []
    seen = set()
    for phrase in phrases:
        for tok in tokenize(phrase):
            if tok in stopwords or LANG_RE.search(tok):
                continue
            canon = canonicalize(tok, synonyms)
            if canon in stopwords:
                continue
            if canon not in whitelist and tok not in whitelist:
                continue
            if canon in seen:
                continue
            seen.add(canon)
            out.append({"term": canon, "field": field, "raw": tok})
    return out


def build_whitelist(key_skills, whitelist_extra):
    """Whitelist токенов канала 2 = токены имён key_skills ∪ доменный словарь."""
    tokens = set(whitelist_extra)
    for s in key_skills:
        tokens.update(tokenize(s["term"]))
        tokens.update(tokenize(s["raw"]))
    return tokens


def mark_covered(items, evidence_text, evidence_tokens):
    for it in items:
        it["covered"] = is_covered(it["term"], evidence_text, evidence_tokens)
    return items


def coverage_pct(covered_count, gap_count):
    total = covered_count + gap_count
    return round(100.0 * covered_count / total, 1) if total else 0.0


def build_plan(resume, vacancy, profile="balance", fidelity="honest", cap=30,
               target_role=None, source_label=""):
    """Каноническое резюме (dict) + спрос вакансии (dict) → план точечной адаптации (dict)."""
    stopwords, synonyms, whitelist_extra = load_lexicon()

    key_skills = collect_key_skills(split_list_field(vacancy.get("key_skills")), synonyms, stopwords)
    whitelist = build_whitelist(key_skills, whitelist_extra)

    req_phrases = split_lines_field(vacancy.get("requirements"))
    resp_phrases = split_lines_field(vacancy.get("responsibilities"))
    nth_phrases = split_lines_field(vacancy.get("nice_to_have"))

    req_terms = collect_field_terms(req_phrases, "requirements", synonyms, stopwords, whitelist)
    resp_terms = collect_field_terms(resp_phrases, "responsibilities", synonyms, stopwords, whitelist)
    nth_terms = collect_field_terms(nth_phrases, "nice_to_have", synonyms, stopwords, whitelist)

    if not key_skills and not (req_terms or resp_terms or nth_terms):
        raise ValueError(
            "A4: в вакансии не распознано ни одного навыка/требования — "
            "проверьте key_skills/requirements/responsibilities/nice_to_have или выберите другую вакансию"
        )

    evidence_text, evidence_tokens = resume_evidence(resume)
    mark_covered(key_skills, evidence_text, evidence_tokens)

    ch1_terms = {s["term"] for s in key_skills}
    channel2_all, seen = [], set(ch1_terms)
    for bucket in (req_terms, nth_terms, resp_terms):
        for it in bucket:
            if it["term"] in seen:
                continue
            seen.add(it["term"])
            channel2_all.append(it)
    mark_covered(channel2_all, evidence_text, evidence_tokens)

    def field_rank(it):
        return (FIELD_PRIORITY.get(it["field"], 0), it["term"])

    cap = cap_for_profile(profile, cap)
    skills_cov = [s for s in key_skills if s["covered"]]
    skills_gap = [s for s in key_skills if not s["covered"]]
    channel1 = [{"term": s["term"], "field": s["field"], "covered": True} for s in skills_cov][:cap]

    ch2_cov = sorted([it for it in channel2_all if it["covered"]], key=field_rank, reverse=True)
    ch2_gap = [it for it in channel2_all if not it["covered"]]
    channel2 = [{"term": it["term"], "field": it["field"], "covered": True} for it in ch2_cov]

    gap = [{"term": s["term"], "field": s["field"], "channel": 1} for s in skills_gap]
    gap += sorted(
        [{"term": it["term"], "field": it["field"], "channel": 2} for it in ch2_gap],
        key=lambda r: FIELD_PRIORITY.get(r["field"], 0),
        reverse=True,
    )

    candidates, inject = [], []
    if fidelity == "augment":
        candidates = list(gap)
    elif fidelity == "overreach":
        inject = list(gap)

    covered_total = len(skills_cov) + len(ch2_cov)
    gap_total = len(skills_gap) + len(ch2_gap)

    return {
        "meta": {
            "generated_at": datetime.now(timezone.utc).isoformat(),
            "mode": "point",
            "profile": profile,
            "fidelity": fidelity,
            "cap": cap,
            "resume": source_label,
            "target_role": target_role or vacancy.get("title") or (resume.get("meta") or {}).get("target_role"),
            "vacancy": {
                "vacancy_id": vacancy.get("vacancy_id"),
                "title": vacancy.get("title"),
                "employer": vacancy.get("employer"),
                "experience": vacancy.get("experience"),
                "url": vacancy.get("url"),
            },
        },
        "coverage": {
            "skills_pct": coverage_pct(len(skills_cov), len(skills_gap)),
            "overall_pct": coverage_pct(covered_total, gap_total),
            "skills_covered": len(skills_cov),
            "skills_gap": len(skills_gap),
            "channel2_covered": len(ch2_cov),
            "gap_total": gap_total,
        },
        "vacancy_demand": {
            "requirements_phrases": req_phrases,
            "responsibilities_phrases": resp_phrases,
            "nice_to_have_phrases": nth_phrases,
        },
        "channel1_skills": channel1,
        "channel2_terms": channel2,
        "gap": gap,
        "candidates": candidates,
        "inject": inject,
    }
