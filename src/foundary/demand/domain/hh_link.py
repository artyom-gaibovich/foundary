"""Разбор ссылки на публичную карточку вакансии hh.ru."""

import re
from urllib.parse import urlsplit

from foundary.common import ApplicationError


def vacancy_link(url: str) -> tuple[str, str]:
    try:
        parsed = urlsplit(url.strip())
        host = parsed.hostname or ""
        match = re.fullmatch(r"/vacancy/([0-9]{1,20})/?", parsed.path)
        valid = (parsed.scheme == "https" and re.fullmatch(r"(?:[a-z0-9-]+\.)*hh\.ru", host)
                 and parsed.port in {None, 443} and parsed.username is None and parsed.password is None)
        if valid and match:
            vacancy_id = match.group(1)
            return vacancy_id, f"https://{host}/vacancy/{vacancy_id}"
    except ValueError:
        pass
    raise ApplicationError("VACANCY_URL_INVALID",
                           "Укажите HTTPS-ссылку на вакансию hh.ru или вставьте описание.")
