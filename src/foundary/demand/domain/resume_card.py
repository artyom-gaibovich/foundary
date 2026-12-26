"""Белый список профессиональных полей и удаление контактов до записи в каталог."""

import re
from datetime import datetime, timezone

from foundary.common import ApplicationError

TEXT = ("title", "region", "total_experience", "job_search_status", "about", "relocation", "business_trips")
LISTS = ("specializations", "employment", "work_format", "courses", "certificates")
BLOCKS = {
    "experience": ("company", "industry", "period", "position", "description"),
    "skills": ("name", "level"), "languages": ("name", "level"),
    "education": ("year", "institution", "program", "level"),
}
CONTACT = re.compile(
    r"(?i)(?:https?://)?(?:www\.)?(?:t\.me|telegram\.me|wa\.me|api\.whatsapp\.com|vk\.me|m\.me)/[^\s,;]+"
    r"|(?:tg|whatsapp)://[^\s,;]+"
    r"|(?<![\w.+%-])[\w.+%-]*@[\w.-]*\w"
    r"|(?<!\w)(?:\+?\d[ ()\u00a0\u2009\u202f.\u2010-\u2015\-]*){9,14}\d(?!\w)"
    r"|\b(?:телеграм(?:м)?|telegram|тг|tg|skype|скайп|whatsapp)(?:\s*[:=]\s*|[ \t]+)@?[a-z][a-z0-9._-]{3,}"
)


def clean(value):
    return CONTACT.sub("[контакт скрыт]", value) if isinstance(value, str) else value


def professional_data(raw):
    result = {k: clean(raw[k]) for k in TEXT if isinstance(raw.get(k), str)}
    if not result.get("title", "").strip():
        raise ApplicationError("HH_RESUME_INVALID", "В резюме нет заголовка.", 502)
    for k in LISTS:
        if isinstance(raw.get(k), list):
            result[k] = [clean(v) for v in raw[k] if isinstance(v, str)]
    for k, fields in BLOCKS.items():
        if isinstance(raw.get(k), list):
            result[k] = [{f: clean(row[f]) for f in fields if type(row.get(f)) in (str, int)}
                         for row in raw[k] if isinstance(row, dict)]
    salary = raw.get("salary")
    if isinstance(salary, dict) and type(salary.get("amount")) is int and 0 <= salary["amount"] <= 10**12:
        result["salary"] = {"amount": salary["amount"], "currency": clean(str(salary.get("currency") or ""))}
        if isinstance(salary.get("text"), str):
            result["salary"]["text"] = clean(salary["text"])
    return result


def timestamp(value):
    if not value:
        return None
    try:
        dt = datetime.fromisoformat(value)
        return dt.astimezone(timezone.utc) if dt.tzinfo else None
    except (ValueError, TypeError, OverflowError):
        return None


def months(value):
    if not value:
        return None
    if "нет опыта" in value.lower() or "без опыта" in value.lower():
        return 0
    years = re.search(r"(\d+)\s*(?:год|лет|г\.)", value)
    part = re.search(r"(\d+)\s*мес", value)
    if not years and not part:
        return None
    return (int(years[1]) * 12 if years else 0) + (int(part[1]) if part else 0)


def searchable(data):
    if isinstance(data, dict):
        return "\n".join(searchable(v) for v in data.values())
    if isinstance(data, list):
        return "\n".join(searchable(v) for v in data)
    return str(data).lower()
