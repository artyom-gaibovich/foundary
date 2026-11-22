"""Лемматизация и расчёт DF и TF для требований и тегов вакансий."""

from __future__ import annotations

import re
from collections import Counter

# Источники анализа: три текстовых (LLM-разбор) + skills (теги key_skills).
TEXT_SOURCES = ("requirements", "responsibilities", "nice_to_have")
ALL_SOURCES = TEXT_SOURCES + ("skills",)

# Токен: слово из букв/цифр, допускаем внутренние . + # - (node.js, c++, ci/cd → ci, cd).
TOKEN_RE = re.compile(r"[a-zа-яё0-9]+(?:[.+#-][a-zа-яё0-9]+)*", re.IGNORECASE)
CYRILLIC_RE = re.compile(r"[а-яё]", re.IGNORECASE)


def build_lemmatizer():
    """MorphAnalyzer + кэш; латиница/тех.токены не лемматизируются."""
    import pymorphy3

    morph = pymorphy3.MorphAnalyzer()
    cache: dict[str, str] = {}

    def lemmatize(token: str) -> str:
        token = token.lower()
        if token in cache:
            return cache[token]
        lemma = morph.parse(token)[0].normal_form if CYRILLIC_RE.search(token) else token
        cache[token] = lemma
        return lemma

    return lemmatize


def word_tokens(text, lemmatize, min_token_len):
    for raw in TOKEN_RE.findall((text or "").lower()):
        if not raw.isdigit():
            lemma = lemmatize(raw)
            if len(lemma) >= min_token_len:
                yield lemma


def skill_terms(text):
    return {term.strip().lower() for term in (text or "").split(",") if term.strip()}


def analyze_words(rows, lemmatize, min_token_len, min_df):
    """[(текст,)] → строки {word, df, df_pct, tf, tf_per_doc}, порог min_df, сортировка как в CSV."""
    word_df: Counter = Counter()   # в скольких вакансиях встречена лемма
    word_tf: Counter = Counter()   # всего вхождений
    for (text,) in rows:
        tokens = Counter(word_tokens(text, lemmatize, min_token_len))
        word_tf.update(tokens)
        word_df.update(tokens.keys())

    total = len(rows)
    out = []
    for lemma, df in word_df.items():
        if df < min_df:
            continue
        tf = word_tf[lemma]
        out.append({
            "word": lemma,
            "df": df,
            "df_pct": round(100 * df / total, 1) if total else 0.0,
            "tf": tf,
            "tf_per_doc": round(tf / df, 2),
        })
    out.sort(key=lambda r: (-r["df"], -r["tf"], r["word"]))
    return out


def analyze_skills(rows, min_df):
    """[(key_skills,)] → строки {skill, df, df_pct}, порог min_df, сортировка как в CSV."""
    skill_df: Counter = Counter()
    for (key_skills,) in rows:
        skill_df.update(skill_terms(key_skills))

    total = len(rows)
    out = []
    for skill, df in skill_df.items():
        if df < min_df:
            continue
        out.append({
            "skill": skill,
            "df": df,
            "df_pct": round(100 * df / total, 1) if total else 0.0,
        })
    out.sort(key=lambda r: (-r["df"], r["skill"]))
    return out
