#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Оркестратор команды cover-letter под ClickHouse.

Письмо пишет агент (по правилам CL) — его готовые md и plain-text тело подаются сюда файлами.
Оркестратор берёт метаданные вакансии из hh.* (если задан vacancy_id) и сохраняет артефакт в
analysis.cover_letter. Файлы output/cover-letters/ не используются.

Пример:
    python3 tools/cover/run_cover.py Version20260912121500 \
        --md /tmp/cover.md --txt /tmp/cover.txt --vacancy 134521684 --policy honest --platform hh
"""

import argparse
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
TOOLS = os.path.dirname(HERE)
sys.path.insert(0, TOOLS)

from store import resume_repo, cover_repo   # noqa: E402
from store.client import get_client         # noqa: E402
from vacancy.resolve import resolve_demand  # noqa: E402


def _read(path, required):
    if not path:
        return None
    try:
        with open(path, encoding="utf-8") as fh:
            return fh.read()
    except FileNotFoundError:
        print(f"Файл не найден: {path}", file=sys.stderr)
        sys.exit(2 if required else 0)


def main(argv=None):
    ap = argparse.ArgumentParser(description="Сохранение сопроводительного письма в analysis.cover_letter (CL).")
    ap.add_argument("resume_version", help="Метка версии резюме (resume.resume.version_label).")
    ap.add_argument("--md", required=True, help="Путь к md-артефакту письма (полный, по шаблону CL).")
    ap.add_argument("--txt", help="Путь к plain-text телу письма (под поле отклика площадки).")
    ap.add_argument("--vacancy", help="Строковый hh-id вакансии (hh.vacancies.vacancy_id); если есть.")
    ap.add_argument("--vacancy-url", dest="vacancy_url", help="Ссылка на страницу вакансии hh (загрузка по сессии).")
    ap.add_argument("--vacancy-title", help="Заголовок вакансии (режим text / если вакансии нет в hh.*).")
    ap.add_argument("--employer", help="Работодатель (режим text / если вакансии нет в hh.*).")
    ap.add_argument("--session", help="Файл сессии hh (storage_state) для режима url.")
    ap.add_argument("--no-headless", action="store_true", help="Показать окно браузера (режим url).")
    ap.add_argument("--candidate", help="Слаг кандидата — уточнитель версии и запись.")
    ap.add_argument("--variant", help="Вариант версии — уточнитель.")
    ap.add_argument("--policy", choices=["honest", "augment", "overreach"], default="honest",
                    help="Политика достоверности письма (по умолчанию honest).")
    ap.add_argument("--platform", default="hh", help="Площадка отклика (по умолчанию hh).")
    ap.add_argument("--language", help="Язык письма (по языку вакансии).")
    args = ap.parse_args(argv)

    body_md = _read(args.md, required=True)
    body_txt = _read(args.txt, required=False)

    client = get_client()
    resume = resume_repo.read_resume_canonical(client, args.resume_version, args.candidate, args.variant)
    candidate = args.candidate or (resume.get("meta") or {}).get("candidate_slug")

    vacancy_id = args.vacancy
    vacancy_title, employer = args.vacancy_title, args.employer
    if args.vacancy or args.vacancy_url:
        try:
            vac, _vac_source = resolve_demand(
                client, vacancy_id=args.vacancy, url=args.vacancy_url,
                session_file=args.session, headless=not args.no_headless)
            vacancy_id = vacancy_id or vac.get("vacancy_id")
            vacancy_title = vacancy_title or vac.get("title")
            employer = employer or vac.get("employer")
        except LookupError as error:
            print(f"Предупреждение: {error} — пишу письмо без метаданных вакансии из hh.*", file=sys.stderr)
        except (ValueError, RuntimeError) as error:
            print(f"Предупреждение: не удалось получить вакансию ({error}) — пишу без её метаданных", file=sys.stderr)

    cover_id = cover_repo.save_cover_letter(
        client, args.resume_version, candidate, body_md, body_txt=body_txt,
        vacancy_id=vacancy_id, vacancy_title=vacancy_title, employer=employer,
        platform=args.platform, credibility_policy=args.policy, language=args.language,
    )

    print(f"Письмо записано: analysis.cover_letter id={cover_id}")
    print(f"Резюме: {args.resume_version} (кандидат {candidate})")
    print(f"Вакансия: {vacancy_title or '—'} (id {vacancy_id or '—'}) — {employer or '—'}")
    print(f"Политика: {args.policy} | площадка: {args.platform} | тело txt: {'есть' if body_txt else 'нет'}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
