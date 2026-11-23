"""Лексикон и детерминированные операции отбора терминов."""

import re

TOKEN_RE = re.compile(r"[a-zа-яё0-9+#/.]+", re.IGNORECASE)
LANG_RE = re.compile(r"(английск|немецк|француз|китайск|\b[abc][12]\b|родной|продвинут)", re.IGNORECASE)

PROFILES = {"monster", "techie", "balance"}


def normalize(text):
    return (text or "").strip().lower()


def tokenize(text):
    return [t for t in TOKEN_RE.findall(normalize(text)) if t]


def normalize_lexicon(lex):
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


def is_covered(term, evidence_text, evidence_tokens):
    toks = tokenize(term)
    if not toks:
        return False
    if len(toks) == 1:
        return toks[0] in evidence_tokens
    if term in evidence_text:
        return True
    return all(t in evidence_tokens for t in toks)


def cap_for_profile(profile, cap):
    if profile == "techie":
        return min(cap, 20)
    return cap
