"""Выгрузка исходных разделов без связей с заданиями и служебных данных."""

import json
from tempfile import SpooledTemporaryFile
from zipfile import ZipFile, ZIP_DEFLATED

from foundary.common import ApplicationError

LIMIT = 4 * 1024 * 1024


def markdown(row):
    d, source = row["resume"], row["source"]
    out = ["# " + d["title"], "Резюме " + row["key"] + " · hh.ru"]
    for field, label in (("id", "ID"), ("url", "Оригинал"), ("updated_at", "Обновлено"),
                         ("published_at", "Опубликовано")):
        if source.get(field):
            out.append(label + " · " + source[field])
    if not row["complete"]:
        out.append("Неполная карточка. Доступны только данные выдачи.")
    for key, label in (("specializations", "Специализации"), ("region", "Регион"), ("job_search_status", "Статус поиска"),
                       ("employment", "Занятость"), ("work_format", "Формат работы"), ("relocation", "Переезд"),
                       ("business_trips", "Командировки"), ("total_experience", "Общий стаж")):
        value = d.get(key)
        if value:
            out.append(label + " · " + (", ".join(value) if isinstance(value, list) else value))
    salary = d.get("salary")
    if salary:
        out.append("Доход · " + (salary.get("text") or f"{salary['amount']} {salary['currency']}"))
    if d.get("experience"):
        out.append("## Опыт работы")
        for job in d["experience"]:
            out.extend(["### " + " · ".join(str(job[k]) for k in ("position", "company") if job.get(k)),
                        " · ".join(str(job[k]) for k in ("period", "industry") if job.get(k)), job.get("description")])
    for key, title in (("skills", "Навыки"), ("languages", "Языки"), ("education", "Образование"),
                       ("courses", "Дополнительное образование"), ("certificates", "Сертификаты")):
        if d.get(key):
            out.append("## " + title)
            for record in d[key]:
                out.append(record if isinstance(record, str) else " · ".join(
                    str(record[k]) for k in ("name", "year", "institution", "program", "level") if record.get(k)))
    if d.get("about"):
        out.extend(["## Обо мне", d["about"]])
    return "\n\n".join(str(s) for s in out if s) + "\n"


def make_archive(rows, *, with_markdown, with_jsonl, include_source):
    archive = SpooledTemporaryFile(max_size=LIMIT)
    try:
        with ZipFile(archive, "w", ZIP_DEFLATED) as z, SpooledTemporaryFile(max_size=LIMIT) as lines:
            count = 0
            for count, item in enumerate(rows, 1):
                key = f"{count:05d}"
                src = {"site": "hh.ru"}
                for k in ("published_at", "updated_at"):
                    if item[k]:
                        src[k] = item[k].isoformat()
                if include_source:
                    src.update(id=item["hh_id"], url="https://hh.ru/resume/" + item["hh_id"])
                row = dict(key=key, complete=item["complete"], source=src, resume=item["resume"])
                if with_markdown:
                    z.writestr(f"markdown/{key}.md", markdown(row))
                if with_jsonl:
                    lines.write((json.dumps(row, ensure_ascii=False) + "\n").encode())
            if not count:
                raise ApplicationError("RESUME_EXPORT_EMPTY", "Нет резюме для выгрузки.")
            if with_jsonl:
                lines.seek(0)
                with z.open("resumes.jsonl", "w", force_zip64=True) as dst:
                    while part := lines.read(65536):
                        dst.write(part)
        archive.seek(0)
        return archive
    except BaseException:
        archive.close()
        raise
