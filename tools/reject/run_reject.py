#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Оркестратор команды reject-analysis под ClickHouse.

Вход — версия резюме из resume.*, вакансия одним из трёх источников (hh-id из hh.*, URL
страницы hh или вставленный текст — см. tools/vacancy/resolve.py) и текст отказа (строкой
или файлом). Опционально берётся последний прогон валидации из analysis.resume_review (сигнал
глубины RJ-007). Выход — разбор в analysis.reject_analysis (+ hypothesis/gap/signal).

Примеры:
    python3 tools/reject/run_reject.py Version20260912121500 134521684 \
        --rejection-text "К сожалению, не хватает опыта с Kubernetes"
    python3 tools/reject/run_reject.py Version20260912121500 \
        --vacancy-url "https://hh.ru/vacancy/134521684" --rejection-file /tmp/reject.txt
    python3 tools/reject/run_reject.py Version20260912121500 --vacancy-file /tmp/vacancy.txt
"""

import argparse
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
TOOLS = os.path.dirname(HERE)
sys.path.insert(0, TOOLS)
sys.path.insert(0, HERE)

from store import resume_repo, reject_repo, review_repo, rules_repo   # noqa: E402
from store.client import get_client                                   # noqa: E402
from vacancy.resolve import resolve_demand                            # noqa: E402
import analyze                                                        # noqa: E402


def main(argv=None):
    ap = argparse.ArgumentParser(description="Разбор отказа: гипотезы причины в analysis.reject_analysis (RJ, UC-003).")
    ap.add_argument("resume_version", help="Метка версии резюме (resume.resume.version_label).")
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
    ap.add_argument("--rejection-text", dest="rejection_text", help="Текст отказа строкой.")
    ap.add_argument("--rejection-file", dest="rejection_file", help="Путь к файлу с текстом отказа.")
    ap.add_argument("--profile", choices=["balance", "monster", "techie"],
                    default="balance", help="Профиль плотности матчинга (по умолчанию balance).")
    ap.add_argument("--cap", type=int, default=30, help="Кэп списка навыков в матчинге (по умолчанию 30).")
    ap.add_argument("--no-review", action="store_true", help="Не подмешивать сигнал глубины из analysis.resume_review.")
    args = ap.parse_args(argv)

    rejection_text = args.rejection_text or ""
    rejection_source = "inline" if args.rejection_text else "none"
    if args.rejection_file:
        try:
            with open(args.rejection_file, encoding="utf-8") as fh:
                rejection_text = fh.read()
        except FileNotFoundError:
            print(f"Файл текста отказа не найден: {args.rejection_file}", file=sys.stderr)
            return 2
        rejection_source = os.path.abspath(args.rejection_file)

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
    review = None if args.no_review else review_repo.fetch_latest_review(client, args.resume_version)
    rj_rule_ids = rules_repo.fetch_rule_ids(client, "RJ")

    try:
        report = analyze.build_report(resume, vacancy, rejection_text=rejection_text, review=review,
                                      profile=args.profile, cap=args.cap,
                                      source_label=args.resume_version, rejection_source=rejection_source,
                                      rj_rule_ids=rj_rule_ids)
    except ValueError as error:
        print(f"Ошибка: {error}", file=sys.stderr)
        return 1

    candidate = args.candidate or (resume.get("meta") or {}).get("candidate_slug")
    reject_id = reject_repo.save_reject_analysis(client, report, args.resume_version, candidate)

    r = report["rejection"]
    v = report["meta"]["vacancy"] or {}
    cov = report["coverage"]
    print(f"Разбор отказа записан: analysis.reject_analysis id={reject_id}")
    print(f"Вакансия: {v.get('title')} (id {v.get('vacancy_id')}) — {v.get('employer')}")
    print(f"Класс отказа: {r['class']} | несёт причину: {'да' if r['carries_cause'] else 'нет (реконструкция)'}")
    print(f"Покрытие требований: навыки {cov.get('skills_pct')}% | общее {cov.get('overall_pct')}%")
    print(f"Гипотез причины: {len(report['hypotheses'])}")
    for h in report["hypotheses"][:5]:
        print(f"  {h['prelim_rank']}. [{h['confidence_prelim']}] {h['statement']} — {h['signal']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
