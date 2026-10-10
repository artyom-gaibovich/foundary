#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Шаг adapt-save: записать план адаптации в analysis.adapt_plan (+adapt_term, adapt_gap).

Выполняется после того, как агент применил план (из adapt-plan) к резюме и сохранил результат
новой версией в resume.* (resume-parse). result_version — метка этой порождённой версии; она
связывает артефакт плана с адаптированным резюме в домене resume.

Пример:
    python3 tools/adapt/run_save.py /tmp/adapt_plan.json \
        --resume-version Version20260912121500 --candidate gaibovich-artem-alekseevich \
        --mode niche --result-version Version20261003010101 --source-ref 20260912121134_node_js
"""

import argparse
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
TOOLS = os.path.dirname(HERE)
sys.path.insert(0, TOOLS)

from store import adapt_repo               # noqa: E402
from store.client import get_client        # noqa: E402


def main(argv=None):
    ap = argparse.ArgumentParser(description="Запись плана адаптации в analysis.adapt_plan (+дети).")
    ap.add_argument("plan_json", help="Путь к план-JSON из adapt-plan.")
    ap.add_argument("--resume-version", required=True, help="Исходная версия резюме (resume.resume.version_label).")
    ap.add_argument("--candidate", required=True, help="Слаг кандидата (resume.candidate.slug).")
    ap.add_argument("--mode", choices=["niche", "point"], default="niche", help="Режим адаптации.")
    ap.add_argument("--result-version", help="Версия резюме, порождённая адаптацией (resume.resume.version_label).")
    ap.add_argument("--source-ref", help="Источник спроса: префикс частотки (niche) или vacancy_id/csv (point).")
    ap.add_argument("--rules", default="",
                    help="Коды применённых правил rules.rule через запятую (напр. 'KW-002,CR-006,PLAT-005').")
    args = ap.parse_args(argv)

    applied_rules = [code.strip() for code in args.rules.split(",") if code.strip()]

    try:
        with open(args.plan_json, encoding="utf-8") as fh:
            plan = json.load(fh)
    except FileNotFoundError:
        print(f"Файл не найден: {args.plan_json}", file=sys.stderr)
        return 2
    except json.JSONDecodeError as error:
        print(f"Некорректный JSON: {error}", file=sys.stderr)
        return 2

    client = get_client()
    plan_id = adapt_repo.save_adapt_plan(
        client, plan, args.resume_version, args.candidate, args.mode,
        result_version=args.result_version, source_ref=args.source_ref,
        applied_rules=applied_rules,
    )

    cov = plan["coverage"]
    skills_pct = cov.get("skills_pct_weighted", cov.get("skills_pct"))
    print(f"План адаптации записан: analysis.adapt_plan id={plan_id} (mode={args.mode})")
    print(f"Исходная версия: {args.resume_version} → результат: {args.result_version or '—'}")
    print(f"Покрытие навыков: {skills_pct}% | канал 2: {cov['channel2_covered']} | gap: {cov['gap_total']}")
    print(f"Применённые правила: {', '.join(applied_rules) if applied_rules else '—'}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
