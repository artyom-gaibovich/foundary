#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Оркестратор команды resume-parse под ClickHouse.

Семантический шаг (извлечение сырого резюме txt/pdf/docx в каноническую JSON-структуру) делает
агент/навык — его результат подаётся сюда как JSON-файл. Детерминированная часть: структурная
валидация (tools/resume/validate.py) и запись новой версии в домен resume (resume.* ). Файлы
output/resumes/ не используются — единственный выход резюме это строки resume.*.

Шаги:
  1. прочитать каноническое резюме из JSON-файла (агент-извлечение);
  2. провалидировать структуру и даты (report не пишется в БД при ошибках);
  3. записать новую версию в resume.* (store.resume_repo.save_resume_canonical).

Пример:
    python3 tools/resume/run_parse.py /tmp/resume_canonical.json
"""

import argparse
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
TOOLS = os.path.dirname(HERE)
sys.path.insert(0, TOOLS)   # для `from store import ...`
sys.path.insert(0, HERE)    # для `import validate`

from store import resume_repo              # noqa: E402
from store.client import get_client        # noqa: E402
import validate                            # noqa: E402


def main(argv=None):
    ap = argparse.ArgumentParser(description="Разбор резюме: валидация canonical JSON и запись версии в resume.*.")
    ap.add_argument("resume_json", help="Путь к каноническому резюме-JSON (результат извлечения агентом).")
    ap.add_argument("--variant", help="Суффикс варианта версии (base | sysanal | nodejs | ...).")
    ap.add_argument("--version-label", help="Явная метка версии; по умолчанию Version<UTC-таймстемп>.")
    args = ap.parse_args(argv)

    try:
        with open(args.resume_json, encoding="utf-8") as fh:
            resume = json.load(fh)
    except FileNotFoundError:
        print(f"Файл не найден: {args.resume_json}", file=sys.stderr)
        return 2
    except json.JSONDecodeError as error:
        print(f"Некорректный JSON: {error}", file=sys.stderr)
        return 2

    errors, warnings = validate.validate(resume)
    if errors:
        print("Резюме не записано — есть структурные ошибки:")
        for item in errors:
            print(f"  [E] {item}")
        return 1

    client = get_client()
    rid, version_label = resume_repo.save_resume_canonical(
        client, resume, version_label=args.version_label, variant=args.variant
    )

    candidate = (resume.get("meta") or {}).get("candidate_slug")
    print(f"Резюме записано: resume.resume id={rid}, version_label={version_label} (кандидат {candidate})")
    if warnings:
        print("Предупреждения:")
        for item in warnings:
            print(f"  [W] {item}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
