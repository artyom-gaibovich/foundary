#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Оркестратор команды hh-publish под ClickHouse (детерминированная сборка плана, dry-run).

Читает каноническое резюме из resume.* (version_label), детерминированно собирает план публикации
(экраны мастера создания или блоки точечной правки) и пишет его в analysis.publication (+шаги).
Справочники hh не разрешаются и запросы не отправляются — живая публикация через браузер
(Playwright + сессия hh) в foundary-порт не входит и выполняется отдельным шагом.

Пример:
    python3 tools/publish/run_publish.py Version20260912121500 --photo-id 198671182 --publish
"""

import argparse
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
TOOLS = os.path.dirname(HERE)
sys.path.insert(0, TOOLS)
sys.path.insert(0, HERE)

from store import resume_repo, publication_repo   # noqa: E402
from store.client import get_client               # noqa: E402
import plan as plan_core                           # noqa: E402


def main(argv=None):
    ap = argparse.ArgumentParser(description="Сборка плана публикации резюме на hh (dry-run) в analysis.publication.")
    ap.add_argument("resume_version", help="Метка версии резюме (resume.resume.version_label).")
    ap.add_argument("--candidate", help="Слаг кандидата — уточнитель версии.")
    ap.add_argument("--variant", help="Вариант версии — уточнитель.")
    ap.add_argument("--resume-hash", help="Hash существующего резюме hh (режим правки); без него — создание с нуля.")
    ap.add_argument("--photo-id", type=int, help="Id уже загруженного фото (нужно для полной публикации).")
    ap.add_argument("--publish", action="store_true", help="Заложить в план выставление видимости «всем работодателям».")
    args = ap.parse_args(argv)

    client = get_client()
    resume = resume_repo.read_resume_canonical(client, args.resume_version, args.candidate, args.variant)

    create_mode = not args.resume_hash
    if create_mode:
        plan = plan_core.build_create_plan(resume, photo_id=args.photo_id, want_publish=args.publish)
    else:
        plan = plan_core.build_edit_plan(resume, args.resume_hash, photo_id=args.photo_id, want_publish=args.publish)

    report = {
        "mode": "dry-run",
        "kind": "create" if create_mode else "edit",
        "publish_visibility": bool(args.publish),
        "plan": plan,
    }

    candidate = args.candidate or (resume.get("meta") or {}).get("candidate_slug")
    publication_id = publication_repo.save_publication(
        client, report, args.resume_version, candidate, photo_id=args.photo_id)

    print(f"План публикации записан: analysis.publication id={publication_id} (dry-run, kind={report['kind']})")
    print(f"Резюме: {args.resume_version} (кандидат {candidate})")
    if create_mode:
        cov = plan["coverage"]
        ready = plan_core.publish_ready(cov)
        print("Покрытие: " + ", ".join(f"{k}={'✓' if cov.get(k) else '—'}" for k in plan_core.REQUIRED_COVERAGE))
        print(f"Шагов в плане: {len(plan['steps'])} | готово к публикации: {'да' if ready else 'нет'}"
              + ("" if ready else f" (нет: {', '.join(plan_core.missing_coverage(cov))})"))
    else:
        print(f"Блоков правки: {len(plan['blocks'])} | записей опыта (preview): {len(plan['experience_preview'])}")
    print("Живая публикация (отправка в браузере) — отдельный шаг, в этот прогон не входит.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
