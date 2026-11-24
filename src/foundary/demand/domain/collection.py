"""Расписание и ограничения задания сбора."""

from datetime import datetime, timedelta, timezone
import re
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from foundary.common import ApplicationError


CARD_FIELDS = ("title", "url", "employer", "description", "key_skills", "salary", "experience",
               "area", "published_at", "archived")
SEARCH_ALIASES = {"golang": "go", "node.js": "nodejs"}


def schedule_zone(name):
    try:
        return ZoneInfo(name)
    except (ZoneInfoNotFoundError, ValueError):
        raise ApplicationError("COLLECTION_TIMEZONE_INVALID", "Укажите часовой пояс IANA, например Europe/Moscow.") from None


def next_collection_at(after, local_time, name):
    zone = schedule_zone(name)
    day = after.astimezone(zone).date()
    planned = datetime.combine(day, local_time, zone).astimezone(timezone.utc)
    if planned <= after:
        planned = datetime.combine(day + timedelta(days=1), local_time, zone).astimezone(timezone.utc)
    return planned


def search_words(value):
    return {SEARCH_ALIASES.get(word, word) for word in re.findall(r"[\w+#]+(?:\.[\w+#]+)*", value.lower())}
