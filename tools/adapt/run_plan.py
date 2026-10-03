#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Шаг adapt-plan: детерминированный план нишевой адаптации как рабочий вход агента.

Читает базовое резюме из resume.* (по version_label), строит план из артефактов частотки
Prospector (внешние CSV) и сохраняет его в JSON-файл — его агент применяет к тексту резюме
(LLM-шаг SS-005). В БД ничего не пишется: артефакт analysis.adapt_plan сохраняется шагом
adapt-save уже с result_version (версией, порождённой адаптацией).

Пример:
    python3 tools/adapt/run_plan.py Version20260912121500 \
        --artifacts-dir /path/word-frequency --prefix 20260912121134_node_js \
        --profile balance --out /tmp/adapt_plan.json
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
import plan as plan_core                   # noqa: E402


def main(argv=None):
    ap = argparse.ArgumentParser(description="План нишевой адаптации из resume.* и частотки Prospector.")
    ap.add_argument("resume_version", help="Метка версии базового резюме (resume.resume.version_label).")
    ap.add_argument("--candidate", help="Слаг кандидата — уточнитель версии.")
    ap.add_argument("--variant", help="Вариант версии — уточнитель версии.")
    ap.add_argument("--artifacts-dir", required=True, help="Каталог артефактов частотки Prospector.")
    ap.add_argument("--prefix", required=True, help="Префикс комплекта, напр. 20260912121134_node_js.")
    ap.add_argument("--profile", choices=sorted(plan_core.PROFILES), default="balance")
    ap.add_argument("--cap", type=int, default=30, help="Кэп списка навыков (по умолчанию 30).")
    ap.add_argument("--target-role", help="Целевая роль (иначе из meta.target_role резюме).")
    ap.add_argument("--out", required=True, help="Куда сохранить план-JSON (рабочий вход агента).")
    args = ap.parse_args(argv)

    skills_p, req_p, resp_p, nth_p = plan_core.resolve_artifacts(args.artifacts_dir, args.prefix)
    for path in (skills_p, req_p, resp_p, nth_p):
        if not os.path.exists(path):
            print(f"Ошибка: артефакт не найден: {path}", file=sys.stderr)
            return 2

    client = get_client()
    resume = resume_repo.read_resume_canonical(client, args.resume_version, args.candidate, args.variant)
    plan = plan_core.build_plan(resume, skills_p, req_p, resp_p, nth_p,
                                profile=args.profile, cap=args.cap,
                                target_role=args.target_role, source_label=args.resume_version)

    os.makedirs(os.path.dirname(os.path.abspath(args.out)), exist_ok=True)
    with open(args.out, "w", encoding="utf-8") as fh:
        json.dump(plan, fh, ensure_ascii=False, indent=2)

    cov = plan["coverage"]
    print(f"План адаптации сохранён (рабочий вход агента): {args.out}")
    print(f"Профиль: {plan['meta']['profile']}, кэп: {plan['meta']['cap']}")
    print(f"Покрытие навыков ниши (взвешенно): {cov['skills_pct_weighted']}%")
    print(f"Навыков covered: {cov['skills_covered']} | канал 1: {len(plan['channel1_skills'])}"
          f" | канал 2: {cov['channel2_covered']} | gap: {cov['gap_total']}")
    print("Дальше: применить план к резюме (LLM), сохранить версию (resume-parse),"
          " затем adapt-save с --result-version.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
