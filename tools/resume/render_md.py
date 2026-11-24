#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Выгрузка резюме из домена resume (resume.*) в Markdown-файл.

Детерминированный рендер: по идентификатору версии (числовой resume.resume.id либо
version_label) собирает каноническое резюме обратно из resume.* (store.resume_repo) и пишет
человекочитаемый Markdown в файл. Имя файла начинается с UTC-таймстемпа (YYYYMMDDTHHMMSSZ),
поэтому список выгрузок сортируется по времени создания лексикографически.

Использование:
    python3 tools/resume/render_md.py <id | version_label> [--candidate <slug>]
        [--variant <v>] [--out-dir <dir>]

Идентификатор позиционный: только цифры — это resume.resume.id, иначе — version_label.
Коды возврата: 0 — файл создан; 1 — версия не найдена/неоднозначна; 2 — ошибка окружения.
"""

import argparse
import datetime as _dt
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
TOOLS = os.path.dirname(HERE)
sys.path.insert(0, TOOLS)   # для `from store import ...`
sys.path.insert(0, os.path.join(TOOLS, "..", "src"))

from foundary.resumes.infrastructure.export_formats import markdown_heading  # noqa: E402
from store import resume_repo              # noqa: E402
from store.client import get_client        # noqa: E402

DEFAULT_OUT_DIR = os.path.join(TOOLS, "..", "out", "resumes")


def resolve_version_label(client, identifier):
    """Идентификатор → version_label. Цифры трактуются как resume.resume.id."""
    if str(identifier).isdigit():
        rows = client.query(
            "SELECT version_label FROM resume.resume WHERE id = {i:UInt64}",
            parameters={"i": int(identifier)},
        ).result_rows
        if not rows:
            raise LookupError(f"резюме с id={identifier} не найдено в resume.resume")
        return rows[0][0]
    return str(identifier)


def _line(parts, sep=" · "):
    """Склейка непустых фрагментов через разделитель."""
    return sep.join(p for p in parts if p)


def render_markdown(resume):
    """Каноническое резюме (dict) → строка Markdown."""
    personal = resume.get("personal") or {}
    contacts = personal.get("contacts") or {}
    location = personal.get("location") or {}
    desired = resume.get("desired_position") or {}
    about = resume.get("about") or {}
    skills = resume.get("skills") or {}
    meta = resume.get("meta") or {}

    out = []
    out.append(markdown_heading(f"Резюме — {personal.get('full_name') or 'без имени'}", 1))
    out.append("")
    title = desired.get("title") or meta.get("target_role")
    if title:
        out.append(f"**Желаемая должность:** {title}")
        out.append("")

    out.append("| Поле | Значение |")
    out.append("|------|----------|")
    rows = [
        ("ФИО", personal.get("full_name")),
        ("Телефон", contacts.get("phone")),
        ("E-mail", contacts.get("email")),
        ("Telegram", contacts.get("telegram")),
        ("Город", _line([location.get("city"), location.get("metro")], ", ")),
        ("Гражданство", personal.get("citizenship")),
        ("Формат работы", desired.get("work_format")),
        ("Занятость", _line(desired.get("employment_type") or [], ", ")),
        ("Специализации", _line(desired.get("specializations") or [], ", ")),
    ]
    for label, value in rows:
        if value:
            out.append(f"| {label} | {value} |")
    out.append("")

    summary = _line([about.get("summary"), about.get("motivation")], "\n\n")
    if summary:
        out.append(markdown_heading("О себе", 2))
        out.append("")
        out.append(summary)
        out.append("")

    professional = skills.get("professional") or []
    languages = skills.get("languages") or []
    if professional or languages:
        out.append(markdown_heading("Навыки", 2))
        out.append("")
        if professional:
            out.append(", ".join(professional))
            out.append("")
        for lang in languages:
            lang = lang or {}
            out.append(f"- {_line([lang.get('language'), lang.get('level')], ' — ')}")
        if languages:
            out.append("")

    experience = resume.get("experience") or []
    if experience:
        out.append(markdown_heading("Опыт работы", 2))
        out.append("")
        for exp in experience:
            exp = exp or {}
            period = exp.get("period") or {}
            head = _line([exp.get("position"), exp.get("company")], " — ")
            out.append(markdown_heading(head or "Место работы", 3))
            out.append("")
            period_line = _line([period.get("start"), period.get("end")], " — ")
            out.append(_line([period_line, exp.get("industry")]))
            out.append("")
            for proj in exp.get("projects") or []:
                proj = proj or {}
                if proj.get("name"):
                    out.append(f"**Проект: {proj['name']}**")
                    out.append("")
                if proj.get("description"):
                    out.append(proj["description"])
                    out.append("")
                achievements = proj.get("achievements") or []
                if achievements:
                    out.append("Достижения:")
                    out.append("")
                    for item in achievements:
                        out.append(f"- {item}")
                    out.append("")
                technologies = proj.get("technologies") or []
                if technologies:
                    out.append(f"**Стек:** {', '.join(technologies)}")
                    out.append("")

    education = resume.get("education") or []
    if education:
        out.append(markdown_heading("Образование", 2))
        out.append("")
        for edu in education:
            edu = edu or {}
            out.append("- " + _line([
                edu.get("level"), edu.get("institution"),
                edu.get("specialty"), str(edu.get("graduation_year") or "") or None,
            ], ", "))
        out.append("")

    return "\n".join(out).rstrip() + "\n"


def main(argv=None):
    ap = argparse.ArgumentParser(description="Выгрузка резюме из resume.* в Markdown-файл.")
    ap.add_argument("identifier", help="resume.resume.id (только цифры) либо version_label.")
    ap.add_argument("--candidate", help="Слаг кандидата — уточнитель неоднозначной версии.")
    ap.add_argument("--variant", help="Вариант версии — уточнитель неоднозначной версии.")
    ap.add_argument("--out-dir", default=DEFAULT_OUT_DIR, help="Каталог выгрузки (по умолчанию out/resumes).")
    args = ap.parse_args(argv)

    try:
        client = get_client()
    except Exception as error:  # noqa: BLE001 — окружение/подключение
        print(f"Не удалось подключиться к ClickHouse: {error}", file=sys.stderr)
        return 2

    try:
        version_label = resolve_version_label(client, args.identifier)
        resume = resume_repo.read_resume_canonical(
            client, version_label, candidate_slug=args.candidate, variant=args.variant
        )
    except LookupError as error:
        print(str(error), file=sys.stderr)
        return 1

    markdown = render_markdown(resume)

    stamp = _dt.datetime.now(_dt.timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    slug = (resume.get("meta") or {}).get("candidate_slug") or "resume"
    name = f"{stamp}_{slug}_{version_label}.md"
    out_dir = os.path.abspath(args.out_dir)
    os.makedirs(out_dir, exist_ok=True)
    path = os.path.join(out_dir, name)
    with open(path, "w", encoding="utf-8") as handle:
        handle.write(markdown)

    print(f"Резюме выгружено: {path}")
    print(f"Версия: {version_label} (кандидат {slug})")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
