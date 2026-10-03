#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Оркестратор команды resume-adapt-diff под ClickHouse.

Производный отчёт: сравнивает две версии резюме из resume.* («было → стало») и, если задан
план адаптации (--plan-id из analysis.adapt_plan), размечает добавленные ключи covered/manual
и ловит gap-утечку. В БД ничего не пишет — артефакт diff не хранится (пересобирается из версий).

Пример:
    python3 tools/diff/run_diff.py Version20260912121500 Version20261002175044 --plan-id 1 --out /tmp/diff.json
"""

import argparse
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
TOOLS = os.path.dirname(HERE)
sys.path.insert(0, TOOLS)
sys.path.insert(0, HERE)

from store import resume_repo, adapt_repo   # noqa: E402
from store.client import get_client         # noqa: E402
import diff                                 # noqa: E402


def main(argv=None):
    ap = argparse.ArgumentParser(description="Diff-отчёт адаптации резюме «было → стало» по версиям resume.*.")
    ap.add_argument("base_version", help="Метка базовой версии резюме (resume.resume.version_label).")
    ap.add_argument("adapted_version", help="Метка адаптированной версии резюме.")
    ap.add_argument("--candidate", help="Слаг кандидата — уточнитель версий.")
    ap.add_argument("--base-variant", help="Вариант базовой версии — уточнитель.")
    ap.add_argument("--adapted-variant", help="Вариант адаптированной версии — уточнитель.")
    ap.add_argument("--plan-id", type=int, help="id плана в analysis.adapt_plan для разметки covered/manual и gap_leak.")
    ap.add_argument("--out", help="Куда сохранить полный отчёт-JSON (для рендера агентом).")
    args = ap.parse_args(argv)

    client = get_client()
    base = resume_repo.read_resume_canonical(client, args.base_version, args.candidate, args.base_variant)
    adapted = resume_repo.read_resume_canonical(client, args.adapted_version, args.candidate, args.adapted_variant)
    plan = adapt_repo.fetch_plan_terms(client, args.plan_id) if args.plan_id else None

    report = diff.build_report(base, adapted, plan=plan, base_label=args.base_version,
                               adapted_label=args.adapted_version,
                               plan_label=(str(args.plan_id) if args.plan_id else None))

    if args.out:
        os.makedirs(os.path.dirname(os.path.abspath(args.out)), exist_ok=True)
        with open(args.out, "w", encoding="utf-8") as fh:
            json.dump(report, fh, ensure_ascii=False, indent=2)

    s = report["summary"]
    print(f"Diff адаптации: {args.base_version} → {args.adapted_version}"
          + (f" (план {args.plan_id})" if args.plan_id else ""))
    print(f"Навыки: +{s['professional_added']} / -{s['professional_removed']} (professional), "
          f"+{s['target_keywords_added']} / -{s['target_keywords_removed']} (target_keywords)")
    print(f"Стек проектов: +{s['technologies_added']} технологий | изменено достижений: {s['achievements_changed']}"
          f" | блоков «о себе»: {s['about_changed']}")
    if s["gap_leaks"]:
        print(f"ВНИМАНИЕ: gap-утечка — {s['gap_leaks']} ключ(ей) не подтверждены опытом", file=sys.stderr)
    if s["warnings"]:
        print(f"Предупреждений: {s['warnings']}")
    if args.out:
        print(f"Полный отчёт: {args.out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
