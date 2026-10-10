#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Оркестратор команды resume-review под ClickHouse.

Вход — каноническое резюме из домена resume (по version_label), выход — артефакт валидации
в домене analysis (resume_review + дети). Файлы output/ не используются.

Шаги:
  1. прочитать каноническое резюме из resume.* (store.resume_repo);
  2. взять коды правил FX и LOG из rules.* (store.review_repo.fetch_fx_rule_ids / fetch_log_rule_ids);
  3. прогнать детерминированный движок (report.build_report);
  4. записать результат в analysis.* (store.review_repo.save_review).

Пример:
    python3 tools/review/run_review.py Version20260912121500
    python3 tools/review/run_review.py Version20260912121500 --candidate gaibovich-artem-alekseevich
"""

import argparse
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
TOOLS = os.path.dirname(HERE)
sys.path.insert(0, TOOLS)   # для `from store import ...`
sys.path.insert(0, HERE)    # для `import report`

from store import resume_repo, review_repo       # noqa: E402
from store.client import get_client              # noqa: E402
import report                                     # noqa: E402


def main(argv=None):
    ap = argparse.ArgumentParser(description="Валидация резюме из БД (FX) с записью в analysis.resume_review.")
    ap.add_argument("resume_version", help="Метка версии резюме (resume.resume.version_label).")
    ap.add_argument("--candidate", help="Слаг кандидата — уточнитель при неоднозначной версии.")
    ap.add_argument("--variant", help="Вариант версии — уточнитель при неоднозначной версии.")
    args = ap.parse_args(argv)

    client = get_client()
    resume = resume_repo.read_resume_canonical(client, args.resume_version, args.candidate, args.variant)
    fx_ids = review_repo.fetch_fx_rule_ids(client)
    log_ids = review_repo.fetch_log_rule_ids(client)
    report_dict = report.build_report(
        resume, source_label=args.resume_version, fx_rule_ids=fx_ids, log_rule_ids=log_ids,
    )

    candidate = args.candidate or (resume.get("meta") or {}).get("candidate_slug")
    review_id = review_repo.save_review(client, report_dict, args.resume_version, candidate)

    s = report_dict["summary"]
    g = report_dict["gate"]
    print(f"Валидация записана: analysis.resume_review id={review_id}")
    print(f"Резюме: {args.resume_version} (кандидат {candidate})")
    print(f"Предварительный вердикт: {s['overall_prelim'].upper()}")
    print(f"Полых пунктов: {s['hollow_achievements']}/{s['achievements_total']} ({int(s['hollow_ratio']*100)}%)")
    print(f"Схожесть стека между работами: {s['cross_job_similarity_avg']}")
    print(f"Гейт адаптации: {'ПРОЙДЕН' if g['proceed_to_adapt'] else 'НЕ ПРОЙДЕН'} — {g['reason']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
