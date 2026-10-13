#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Шаг adapt-plan-point: детерминированный план точечной адаптации под одну вакансию.

Читает базовое резюме из resume.* (version_label) и спрос вакансии одним из трёх источников
(hh-id из hh.*, URL страницы hh или вставленный текст — см. tools/vacancy/resolve.py), строит
план и сохраняет его в JSON-файл — рабочий вход агента (LLM-шаг SS-006). В БД ничего не пишется:
артефакт analysis.adapt_plan сохраняется шагом adapt-save с result_version.

Примеры:
    python3 tools/adapt/run_plan_point.py Version20260912121500 134521684 \
        --profile balance --fidelity honest --out /tmp/adapt_plan_point.json
    python3 tools/adapt/run_plan_point.py Version20260912121500 \
        --vacancy-url "https://hh.ru/vacancy/134521684" --out /tmp/adapt_plan_point.json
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
from vacancy.resolve import resolve_demand  # noqa: E402
import plan_point                          # noqa: E402


def main(argv=None):
    ap = argparse.ArgumentParser(description="План точечной адаптации из resume.* и вакансии (hh-id/URL/текст).")
    ap.add_argument("resume_version", help="Метка версии базового резюме (resume.resume.version_label).")
    ap.add_argument("vacancy_id", nargs="?", help="Строковый hh-id вакансии (hh.vacancies.vacancy_id).")
    ap.add_argument("--vacancy-url", dest="vacancy_url", help="Ссылка на страницу вакансии hh (загрузка по сессии).")
    ap.add_argument("--vacancy-text", dest="vacancy_text", help="Текст вакансии строкой.")
    ap.add_argument("--vacancy-file", dest="vacancy_file", help="Путь к файлу с текстом вакансии.")
    ap.add_argument("--vacancy-title", dest="vacancy_title", help="Заголовок вакансии (для режима text).")
    ap.add_argument("--employer", help="Работодатель (для режима text).")
    ap.add_argument("--session", help="Файл сессии hh (storage_state) для режима url.")
    ap.add_argument("--no-headless", action="store_true", help="Показать окно браузера (режим url).")
    ap.add_argument("--candidate", help="Слаг кандидата — уточнитель версии.")
    ap.add_argument("--variant", help="Вариант версии — уточнитель версии.")
    ap.add_argument("--profile", choices=sorted(plan_point.PROFILES), default="balance")
    ap.add_argument("--fidelity", choices=sorted(plan_point.FIDELITIES), default="honest")
    ap.add_argument("--cap", type=int, default=30, help="Кэп списка навыков (по умолчанию 30).")
    ap.add_argument("--target-role", help="Целевая роль (иначе title вакансии или meta.target_role).")
    ap.add_argument("--out", required=True, help="Куда сохранить план-JSON (рабочий вход агента).")
    args = ap.parse_args(argv)

    vacancy_text = args.vacancy_text or ""
    if args.vacancy_file:
        try:
            with open(args.vacancy_file, encoding="utf-8") as fh:
                vacancy_text = fh.read()
        except FileNotFoundError:
            print(f"Файл текста вакансии не найден: {args.vacancy_file}", file=sys.stderr)
            return 2

    client = get_client()
    resume = resume_repo.read_resume_canonical(client, args.resume_version, args.candidate, args.variant)
    try:
        vacancy, _vac_source = resolve_demand(
            client, vacancy_id=args.vacancy_id, url=args.vacancy_url,
            text=(vacancy_text or None), title=args.vacancy_title, employer=args.employer,
            session_file=args.session, headless=not args.no_headless)
    except (ValueError, LookupError) as error:
        print(f"Ошибка: {error}", file=sys.stderr)
        return 2
    except RuntimeError as error:
        print(f"Ошибка загрузки вакансии по URL: {error}", file=sys.stderr)
        return 2
    try:
        plan = plan_point.build_plan(resume, vacancy, profile=args.profile, fidelity=args.fidelity,
                                     cap=args.cap, target_role=args.target_role,
                                     source_label=args.resume_version)
    except ValueError as error:
        print(f"Ошибка: {error}", file=sys.stderr)
        return 1

    os.makedirs(os.path.dirname(os.path.abspath(args.out)), exist_ok=True)
    with open(args.out, "w", encoding="utf-8") as fh:
        json.dump(plan, fh, ensure_ascii=False, indent=2)

    cov = plan["coverage"]
    m = plan["meta"]
    print(f"План точечной адаптации сохранён (рабочий вход агента): {args.out}")
    print(f"Вакансия: {m['vacancy']['title']} (id {m['vacancy']['vacancy_id']}) — {m['vacancy']['employer']}")
    print(f"Профиль: {m['profile']}, достоверность: {m['fidelity']}, кэп: {m['cap']}")
    print(f"Покрытие навыков вакансии: {cov['skills_pct']}% | общее: {cov['overall_pct']}%")
    print(f"Навыков covered: {cov['skills_covered']} | канал 1: {len(plan['channel1_skills'])}"
          f" | канал 2: {cov['channel2_covered']} | gap: {cov['gap_total']}"
          f" | кандидатов: {len(plan['candidates'])} | к инжекту: {len(plan['inject'])}")
    print("Дальше: применить план к резюме (LLM), сохранить версию (resume-parse),"
          " затем adapt-save --mode point --source-ref <vacancy_id>.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
