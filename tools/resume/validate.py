#!/usr/bin/env python3
"""Структурная валидация резюме-JSON.

Перенесён из cv-system/tools/resume/validate.py без изменений логики: чистое детерминированное
ядро. Проверяет обязательные поля, форматы и диапазоны дат согласно канонической схеме резюме
(cv-system/tools/resume/schema.json). Семантические проверки (соответствие целевой роли
содержанию опыта) остаются за LLM-частью.

Использование как ядро: from validate import validate; errors, warnings = validate(data).

Использование как CLI:
    python3 tools/resume/validate.py <resume.json> [--json]

Коды возврата:
    0 — ошибок нет (предупреждения допустимы);
    1 — есть ошибки;
    2 — файл не читается или не является корректным JSON.
"""

import argparse
import datetime
import json
import re
import sys

MONTH_RE = re.compile(r"^\d{4}-\d{2}$")


def parse_month(value):
    """Возвращает порядковый номер месяца (год*12+месяц), 'present', 'invalid' или None."""
    if value is None:
        return None
    if value == "present":
        return "present"
    text = str(value)
    if not MONTH_RE.match(text):
        return "invalid"
    year, month = (int(part) for part in text.split("-"))
    if not 1 <= month <= 12:
        return "invalid"
    return year * 12 + (month - 1)


def validate(data):
    """Возвращает кортеж (errors, warnings) — списки строк на русском языке."""
    errors = []
    warnings = []

    personal = data.get("personal") or {}
    if not str(personal.get("full_name") or "").strip():
        errors.append("personal.full_name: не заполнено обязательное поле ФИО")

    contacts = personal.get("contacts") or {}
    has_contact = any(
        contacts.get(key) for key in ("phone", "email", "telegram")
    ) or bool(contacts.get("other"))
    if not has_contact:
        warnings.append("personal.contacts: не указан ни один контакт")

    experience = data.get("experience")
    if not isinstance(experience, list) or not experience:
        errors.append("experience: обязательный раздел, требуется минимум одна запись опыта")
        experience = []

    today = datetime.date.today()
    current_month = today.year * 12 + (today.month - 1)
    intervals = []

    for index, exp in enumerate(experience):
        tag = f"experience[{index}]"
        exp = exp or {}
        if not str(exp.get("company") or "").strip():
            errors.append(f"{tag}.company: не указана компания")
        if not str(exp.get("position") or "").strip():
            errors.append(f"{tag}.position: не указана должность")

        projects = exp.get("projects")
        if not isinstance(projects, list) or not projects:
            errors.append(
                f"{tag}.projects: обязателен минимум один проект — достижения и стек хранятся внутри проекта"
            )
            projects = []
        for pindex, proj in enumerate(projects):
            proj = proj or {}
            ptag = f"{tag}.projects[{pindex}]"
            has_name = bool(str(proj.get("name") or "").strip())
            has_desc = bool(str(proj.get("description") or "").strip())
            if not has_name and not has_desc:
                warnings.append(
                    f"{ptag}: у проекта нет ни названия, ни описания — непонятно, что это за проект"
                )
            if not (proj.get("achievements") or proj.get("technologies")):
                warnings.append(
                    f"{ptag}: у проекта нет ни достижений, ни технологий"
                )

        period = exp.get("period") or {}
        start = parse_month(period.get("start"))
        end = parse_month(period.get("end"))

        if start is None:
            errors.append(f"{tag}.period.start: не указан период начала работы")
        elif start == "invalid":
            errors.append(f"{tag}.period.start: неверный формат даты, ожидается YYYY-MM")

        if end is None:
            warnings.append(
                f"{tag}.period.end: не указан конец периода — неясно, продолжается ли работа "
                "(для текущего места используйте \"present\")"
            )
        elif end == "invalid":
            errors.append(f"{tag}.period.end: неверный формат даты, ожидается YYYY-MM или present")

        start_num = start if isinstance(start, int) else None
        end_num = current_month if end == "present" else (end if isinstance(end, int) else None)

        if start_num is not None and end_num is not None and end_num < start_num:
            errors.append(f"{tag}.period: конец периода раньше начала")
        if start_num is not None and start_num > current_month:
            warnings.append(f"{tag}.period.start: дата начала в будущем")
        if isinstance(end, int) and end > current_month:
            warnings.append(f"{tag}.period.end: дата конца в будущем")
        if start_num is not None and end_num is not None:
            intervals.append((start_num, end_num, tag))

    intervals.sort()
    for earlier, later in zip(intervals, intervals[1:]):
        if later[0] < earlier[1]:
            warnings.append(
                f"Пересечение периодов {earlier[2]} и {later[2]} — проверьте параллельную занятость"
            )

    for index, edu in enumerate(data.get("education") or []):
        year = (edu or {}).get("graduation_year")
        if year is None:
            continue
        try:
            year_num = int(year)
        except (TypeError, ValueError):
            warnings.append(f"education[{index}].graduation_year: значение не является числом")
            continue
        if not 1950 <= year_num <= today.year + 6:
            warnings.append(
                f"education[{index}].graduation_year: год {year_num} вне разумного диапазона"
            )

    desired = data.get("desired_position") or {}
    if not str(desired.get("title") or "").strip():
        warnings.append("desired_position.title: желаемая должность не указана")

    return errors, warnings


def main(argv=None):
    parser = argparse.ArgumentParser(description="Структурная валидация резюме-JSON")
    parser.add_argument("path", help="Путь к файлу резюме в формате JSON")
    parser.add_argument("--json", action="store_true", help="Вывести отчёт в формате JSON")
    args = parser.parse_args(argv)

    try:
        with open(args.path, encoding="utf-8") as handle:
            data = json.load(handle)
    except FileNotFoundError:
        print(f"Файл не найден: {args.path}", file=sys.stderr)
        return 2
    except json.JSONDecodeError as error:
        print(f"Некорректный JSON: {error}", file=sys.stderr)
        return 2

    errors, warnings = validate(data)

    if args.json:
        report = {"errors": errors, "warnings": warnings, "ok": not errors}
        print(json.dumps(report, ensure_ascii=False, indent=2))
    else:
        if errors:
            print("Ошибки:")
            for item in errors:
                print(f"  [E] {item}")
        if warnings:
            print("Предупреждения:")
            for item in warnings:
                print(f"  [W] {item}")
        if not errors and not warnings:
            print("Проверка пройдена: ошибок и предупреждений нет.")
        elif not errors:
            print("Проверка пройдена: ошибок нет, есть предупреждения.")

    return 1 if errors else 0


if __name__ == "__main__":
    sys.exit(main())
