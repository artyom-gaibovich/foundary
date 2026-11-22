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

from pathlib import Path
import sys

# Команды tools запускаются напрямую в отдельном виртуальном окружении.
sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "src"))
from foundary.demand.domain.frequency import (  # noqa: E402
    ALL_SOURCES, CYRILLIC_RE, TEXT_SOURCES, TOKEN_RE, analyze_skills, analyze_words, build_lemmatizer,
)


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
