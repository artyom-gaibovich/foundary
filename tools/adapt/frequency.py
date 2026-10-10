#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Частотный анализ спроса ниши из hh.* — замена внешних CSV Prospector прямым SQL.

Повторяет ядро DAG word_frequency (career-system): лемматизирует тексты LLM-разбора
(pymorphy3) и считает df/df_pct/tf/tf_per_doc, а теги key_skills агрегирует как фразы целиком
с df/df_pct. Выдаёт строки в той же форме, что прежде читались из words.csv/skills.csv, —
их потребляет детерминированное ядро plan.py без изменений. Выборку из БД делает
store.frequency_repo; здесь — только лемматизация и подсчёт (чистый Python + pymorphy3).

Метрики:
  df         — в скольких вакансиях встретилась лемма (документная частота),
  df_pct     — доля вакансий, %,
  tf         — всего вхождений в корпусе,
  tf_per_doc — среднее число вхождений на вакансию, где лемма есть (tf/df).
"""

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


def analyze_words(rows, lemmatize, min_token_len, min_df):
    """[(текст,)] → строки {word, df, df_pct, tf, tf_per_doc}, порог min_df, сортировка как в CSV."""
    word_df: Counter = Counter()   # в скольких вакансиях встречена лемма
    word_tf: Counter = Counter()   # всего вхождений
    for (text,) in rows:
        seen = set()
        for raw in TOKEN_RE.findall((text or "").lower()):
            if raw.isdigit():
                continue
            lemma = lemmatize(raw)
            if len(lemma) < min_token_len:
                continue
            word_tf[lemma] += 1
            seen.add(lemma)
        for lemma in seen:
            word_df[lemma] += 1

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
        if key_skills:
            for skill in {c.strip().lower() for c in key_skills.split(",") if c.strip()}:
                skill_df[skill] += 1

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


def build_niche_demand(client, *, search_query=None, experience=None, min_df=2,
                       min_token_len=3, sources=ALL_SOURCES, extract_prompt_id=None):
    """hh.* → спрос ниши по источникам: dict {source: строки} в форме words.csv/skills.csv.

    Источники не из ALL_SOURCES отбрасываются; не выбранный источник остаётся пустым списком.
    Лемматизатор строится лениво — только если выбран хотя бы один текстовый источник.
    """
    from store import frequency_repo

    chosen = [s for s in ALL_SOURCES if s in set(sources)]
    if not chosen:
        raise ValueError(
            "не выбран ни один источник (sources): нужен хотя бы один из "
            "skills/requirements/responsibilities/nice_to_have"
        )

    demand = {s: [] for s in ALL_SOURCES}
    lemmatize = None
    for source in chosen:
        if source == "skills":
            rows = frequency_repo.fetch_skills_rows(
                client, search_query=search_query, experience=experience)
            demand["skills"] = analyze_skills(rows, min_df)
        else:
            if lemmatize is None:
                lemmatize = build_lemmatizer()
            rows = frequency_repo.fetch_text_rows(
                client, source, search_query=search_query,
                experience=experience, extract_prompt_id=extract_prompt_id)
            demand[source] = analyze_words(rows, lemmatize, min_token_len, min_df)
    return demand
