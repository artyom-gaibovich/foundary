#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Шаг adapt-plan: детерминированный план нишевой адаптации как рабочий вход агента.

Читает базовое резюме из resume.* (по version_label) и собирает частотный спрос ниши прямым
SQL по общей БД hh.* (frequency.build_niche_demand) — внешние CSV Prospector больше не нужны.
План сохраняется в JSON-файл, его агент применяет к тексту резюме (LLM-шаг SS-005). В БД ничего
не пишется: артефакт analysis.adapt_plan сохраняется шагом adapt-save уже с result_version.

Фильтры ниши повторяют формы DAG word_frequency (career-system): search_query, experience,
min_df, min_token_len, sources, extract_prompt_id. Пустой search_query — вся база; пустой
experience — любой опыт.

Пример:
    python3 tools/adapt/run_plan.py Version20260912121500 \
        --search-query "node.js" --experience between3And6 --experience moreThan6 \
        --min-df 3 --profile balance --out /tmp/adapt_plan.json
"""

import argparse
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
TOOLS = os.path.dirname(HERE)
sys.path.insert(0, TOOLS)
sys.path.insert(0, HERE)

from store import resume_repo              # noqa: E402
from store.client import get_client        # noqa: E402
from store.frequency_repo import EXPERIENCE_VALUES  # noqa: E402
import plan as plan_core                   # noqa: E402
import frequency                           # noqa: E402


def main(argv=None):
    ap = argparse.ArgumentParser(description="План нишевой адаптации из resume.* и частотки hh.*.")
    ap.add_argument("resume_version", help="Метка версии базового резюме (resume.resume.version_label).")
    ap.add_argument("--candidate", help="Слаг кандидата — уточнитель версии.")
    ap.add_argument("--variant", help="Вариант версии — уточнитель версии.")
    ap.add_argument("--search-query", default="",
                    help="Фильтр hh.vacancies.search_query (пусто — вся база).")
    ap.add_argument("--experience", action="append", choices=list(EXPERIENCE_VALUES), default=[],
                    help="Фильтр по опыту hh (можно повторить; пусто — любой опыт).")
    ap.add_argument("--min-df", type=int, default=2, help="Минимальная документная частота (df).")
    ap.add_argument("--min-token-len", type=int, default=3, help="Минимальная длина слова.")
    ap.add_argument("--sources", nargs="+", choices=list(frequency.ALL_SOURCES),
                    default=list(frequency.ALL_SOURCES),
                    help="Источники частотки (по умолчанию все четыре — нужны для полного плана).")
    ap.add_argument("--extract-prompt-id", type=int, default=0,
                    help="Разбор какого промпта брать (0 — последний).")
    ap.add_argument("--profile", choices=sorted(plan_core.PROFILES), default="balance")
    ap.add_argument("--cap", type=int, default=30, help="Кэп списка навыков (по умолчанию 30).")
    ap.add_argument("--target-role", help="Целевая роль (иначе из meta.target_role резюме).")
    ap.add_argument("--out", required=True, help="Куда сохранить план-JSON (рабочий вход агента).")
    args = ap.parse_args(argv)

    search_query = (args.search_query or "").strip() or None
    experience = [e for e in EXPERIENCE_VALUES if e in set(args.experience)] or None
    extract_prompt_id = args.extract_prompt_id or None

    client = get_client()
    resume = resume_repo.read_resume_canonical(client, args.resume_version, args.candidate, args.variant)

    try:
        demand = frequency.build_niche_demand(
            client, search_query=search_query, experience=experience,
            min_df=args.min_df, min_token_len=args.min_token_len,
            sources=args.sources, extract_prompt_id=extract_prompt_id)
    except ValueError as error:
        print(f"Ошибка: {error}", file=sys.stderr)
        return 1

    niche = {
        "search_query": search_query,
        "experience": experience,
        "min_df": args.min_df,
        "min_token_len": args.min_token_len,
        "sources": [s for s in frequency.ALL_SOURCES if s in set(args.sources)],
        "extract_prompt_id": extract_prompt_id,
    }
    plan = plan_core.build_plan(
        resume, demand["skills"], demand["requirements"],
        demand["responsibilities"], demand["nice_to_have"],
        profile=args.profile, cap=args.cap,
        target_role=args.target_role, source_label=args.resume_version, niche=niche)

    os.makedirs(os.path.dirname(os.path.abspath(args.out)), exist_ok=True)
    with open(args.out, "w", encoding="utf-8") as fh:
        json.dump(plan, fh, ensure_ascii=False, indent=2)

    cov = plan["coverage"]
    print(f"План адаптации сохранён (рабочий вход агента): {args.out}")
    print(f"Ниша: search_query={search_query or '(вся база)'} | опыт={experience or 'любой'}"
          f" | источники={','.join(niche['sources'])} | min_df={args.min_df}")
    print(f"Профиль: {plan['meta']['profile']}, кэп: {plan['meta']['cap']}")
    print(f"Покрытие навыков ниши (взвешенно): {cov['skills_pct_weighted']}%")
    print(f"Навыков covered: {cov['skills_covered']} | канал 1: {len(plan['channel1_skills'])}"
          f" | канал 2: {cov['channel2_covered']} | gap: {cov['gap_total']}")
    print("Дальше: применить план к резюме (LLM), сохранить версию (resume-parse),"
          " затем adapt-save с --result-version.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
