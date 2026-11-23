#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Детерминированное ядро нишевой адаптации: план адаптации из частотки ниши и резюме.

Перенесён из cv-system/tools/adapt/plan.py. Отличия адаптации под foundary:
  * build_plan принимает каноническое резюме как dict (а не путь к файлу) — читается из resume.*;
  * частотный анализ ниши собирается прямым SQL по общей БД hh.* (tools/adapt/frequency.py),
    а не читается из внешних CSV Prospector: build_plan получает уже готовые строки спроса
    по четырём источникам (skills/requirements/responsibilities/nice_to_have) в той же форме,
    что раньше лежала в words.csv/skills.csv.

Реализует SS-002 (словарь спроса ниши), SS-003 (covered/gap по evidence резюме), SS-004 (список
навыков под кэп). Формулировки (SS-005) — LLM-часть поверх этого плана. Чистый Python 3.
"""

from datetime import datetime, timezone
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "src"))
from foundary.resumes.domain.adaptation_terms import (  # noqa: E402
    LANG_RE, PROFILES, TOKEN_RE, build_whitelist, canonicalize, cap_for_profile,
    is_covered, load_skills, load_words, normalize, normalize_lexicon, parse_float, tokenize,
)

LEXICON_PATH = Path(__file__).resolve().parents[2] / "src/foundary/resumes/domain/adaptation_lexicon.json"


def load_lexicon(path=LEXICON_PATH):
    with open(path, encoding="utf-8") as source:
        return normalize_lexicon(json.load(source))


def resume_evidence(resume):
    """Собирает текст-подтверждение и множество токенов из базового резюме."""
    chunks = []
    skills = resume.get("skills") or {}
    chunks.extend(skills.get("professional") or [])
    chunks.extend(skills.get("target_keywords") or [])
    for exp in resume.get("experience") or []:
        if exp.get("position"):
            chunks.append(exp["position"])
        for proj in exp.get("projects") or []:
            proj = proj or {}
            chunks.extend(proj.get("technologies") or [])
            chunks.extend(proj.get("achievements") or [])
            if proj.get("name"):
                chunks.append(proj["name"])
            if proj.get("description"):
                chunks.append(proj["description"])
    about = resume.get("about") or {}
    for key in ("summary", "motivation"):
        if about.get(key):
            chunks.append(about[key])
    text = normalize(" ; ".join(str(c) for c in chunks))
    return text, set(tokenize(text))


def split_covered(items, evidence_text, evidence_tokens):
    covered, gap = [], []
    for it in items:
        rec = dict(it, covered=is_covered(it["term"], evidence_text, evidence_tokens))
        (covered if rec["covered"] else gap).append(rec)
    return covered, gap


def weighted_coverage(covered, gap):
    total = sum(x["df_pct"] for x in covered) + sum(x["df_pct"] for x in gap)
    if total <= 0:
        return 0.0
    return round(100.0 * sum(x["df_pct"] for x in covered) / total, 1)


def build_plan(resume, skills_rows, req_rows, resp_rows, nice_to_have_rows,
               profile="balance", cap=30, target_role=None, source_label="", niche=None):
    """Каноническое резюме (dict) + 4 набора строк спроса ниши → план адаптации (dict).

    skills_rows/req_rows/resp_rows/nice_to_have_rows — строки частотки из hh.* (frequency.py)
    в форме words.csv/skills.csv. niche — фильтры частотки для meta (search_query, experience,
    sources и пр.), чтобы план фиксировал, по какому спросу он собран.
    """
    stopwords, synonyms, whitelist_extra = load_lexicon()

    skills = load_skills(skills_rows, synonyms, stopwords)
    whitelist = build_whitelist(skills, whitelist_extra)
    requirements = load_words(req_rows, synonyms, stopwords, whitelist)
    responsibilities = load_words(resp_rows, synonyms, stopwords, whitelist)
    nice_to_have = load_words(nice_to_have_rows, synonyms, stopwords, whitelist)

    evidence_text, evidence_tokens = resume_evidence(resume)

    skills_cov, skills_gap = split_covered(skills, evidence_text, evidence_tokens)
    req_cov, req_gap = split_covered(requirements, evidence_text, evidence_tokens)
    resp_cov, resp_gap = split_covered(responsibilities, evidence_text, evidence_tokens)
    nth_cov, nth_gap = split_covered(nice_to_have, evidence_text, evidence_tokens)

    cap = cap_for_profile(profile, cap)
    channel1 = skills_cov[:cap]

    seen = set(s["term"] for s in channel1)
    channel2 = []
    for bucket, source in ((req_cov, "requirements"),
                           (resp_cov, "responsibilities"),
                           (nth_cov, "nice_to_have")):
        for it in bucket:
            if it["term"] in seen:
                continue
            seen.add(it["term"])
            channel2.append(dict(it, source=source))
    channel2.sort(key=lambda r: r["df_pct"], reverse=True)

    gap_seen, gap = set(), []
    for bucket, source in ((skills_gap, "skills"), (req_gap, "requirements"),
                           (resp_gap, "responsibilities"), (nth_gap, "nice_to_have")):
        for it in bucket:
            if it["term"] in gap_seen:
                continue
            gap_seen.add(it["term"])
            gap.append({"term": it["term"], "df_pct": it["df_pct"], "source": source})
    gap.sort(key=lambda r: r["df_pct"], reverse=True)

    return {
        "meta": {
            "generated_at": datetime.now(timezone.utc).isoformat(),
            "profile": profile,
            "cap": cap,
            "resume": source_label,
            "target_role": target_role or (resume.get("meta") or {}).get("target_role"),
            "niche": niche or {},
        },
        "coverage": {
            "skills_pct_weighted": weighted_coverage(skills_cov, skills_gap),
            "skills_covered": len(skills_cov),
            "skills_gap": len(skills_gap),
            "channel2_covered": len(channel2),
            "gap_total": len(gap),
        },
        "channel1_skills": channel1,
        "channel2_terms": channel2,
        "gap": gap,
    }
