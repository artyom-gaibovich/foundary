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

import os
import re
from datetime import datetime, timezone

HERE = os.path.dirname(os.path.abspath(__file__))
LEXICON_PATH = os.path.join(HERE, "lexicon.json")

TOKEN_RE = re.compile(r"[a-zа-яё0-9+#/.]+", re.IGNORECASE)
LANG_RE = re.compile(r"(английск|немецк|француз|китайск|\b[abc][12]\b|родной|продвинут)", re.IGNORECASE)

PROFILES = {"monster", "techie", "balance"}


def normalize(text):
    return (text or "").strip().lower()


def tokenize(text):
    return [t for t in TOKEN_RE.findall(normalize(text)) if t]


def load_lexicon(path=LEXICON_PATH):
    import json
    with open(path, encoding="utf-8") as fh:
        lex = json.load(fh)
    return (
        set(normalize(w) for w in lex.get("stopwords", [])),
        {normalize(k): normalize(v) for k, v in lex.get("synonyms", {}).items()},
        set(normalize(w) for w in lex.get("whitelist_extra", [])),
    )


def canonicalize(term, synonyms):
    t = normalize(term)
    return synonyms.get(t, t)


def parse_float(value):
    try:
        return float(str(value).replace(",", "."))
    except (TypeError, ValueError):
        return 0.0


def load_skills(rows, synonyms, stopwords):
    """Строки спроса skills: skill, df, df_pct. Дедуп по канону (max df_pct)."""
    best = {}
    for row in rows:
        name = normalize(row.get("skill") or row.get("word"))
        if not name or name in stopwords or LANG_RE.search(name):
            continue
        toks = tokenize(name)
        if toks and all(t in stopwords for t in toks):
            continue
        canon = canonicalize(name, synonyms)
        pct = parse_float(row.get("df_pct"))
        if canon not in best or pct > best[canon]["df_pct"]:
            best[canon] = {"term": canon, "df_pct": pct, "raw": name}
    return sorted(best.values(), key=lambda r: r["df_pct"], reverse=True)


def load_words(rows, synonyms, stopwords, whitelist):
    """Строки спроса requirements/responsibilities/nice_to_have. Только термины из whitelist."""
    best = {}
    for row in rows:
        word = normalize(row.get("word") or row.get("skill"))
        if not word or word in stopwords:
            continue
        canon = canonicalize(word, synonyms)
        if canon not in whitelist and word not in whitelist:
            continue
        pct = parse_float(row.get("df_pct"))
        if canon not in best or pct > best[canon]["df_pct"]:
            best[canon] = {"term": canon, "df_pct": pct, "raw": word}
    return sorted(best.values(), key=lambda r: r["df_pct"], reverse=True)


def build_whitelist(skills, whitelist_extra):
    """Whitelist токенов канала 2 = токены всех имён навыков ∪ доменный словарь."""
    tokens = set(whitelist_extra)
    for s in skills:
        tokens.update(tokenize(s["term"]))
        tokens.update(tokenize(s["raw"]))
    return tokens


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


def is_covered(term, evidence_text, evidence_tokens):
    toks = tokenize(term)
    if not toks:
        return False
    if len(toks) == 1:
        return toks[0] in evidence_tokens
    if term in evidence_text:
        return True
    return all(t in evidence_tokens for t in toks)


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


def cap_for_profile(profile, cap):
    if profile == "techie":
        return min(cap, 20)
    return cap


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
