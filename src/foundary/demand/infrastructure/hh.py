"""Загрузка одной вакансии через публичный HTTP-интерфейс hh."""

import http.client
from html.parser import HTMLParser
import json
import re
from urllib.error import HTTPError, URLError
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener

from foundary.common import ApplicationError
from foundary.demand.domain.workspace import vacancy_record


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


class DescriptionText(HTMLParser):
    def __init__(self):
        super().__init__()
        self.parts = []

    def handle_starttag(self, tag, attrs):
        if tag in {"p", "br", "li", "div", "h1", "h2", "h3"}:
            self.parts.append("\n")

    def handle_data(self, data):
        self.parts.append(data)

    def text(self):
        return "\n".join(line.strip() for line in "".join(self.parts).splitlines() if line.strip())


class HhVacancyReader:
    def resolve(self, url):
        try:
            parsed = urlsplit(url)
            host = parsed.hostname or ""
            match = re.fullmatch(r"/vacancy/([0-9]{1,20})/?", parsed.path)
            valid = (parsed.scheme == "https" and (host == "hh.ru" or host.endswith(".hh.ru"))
                     and parsed.port in {None, 443} and parsed.username is None and parsed.password is None)
        except ValueError:
            valid = False
        if not valid or not match:
            raise ApplicationError("VACANCY_URL_INVALID",
                                   "Укажите HTTPS-ссылку на вакансию hh.ru или вставьте описание.")
        vacancy_id = match.group(1)
        request = Request(f"https://api.hh.ru/vacancies/{vacancy_id}",
                          headers={"User-Agent": "foundary/0.1", "Accept": "application/json"})
        limit = 1024 * 1024
        try:
            with build_opener(NoRedirect()).open(request, timeout=6) as response:
                raw = response.read(limit + 1)
            if len(raw) > limit:
                raise ValueError()
            data = json.loads(raw)
            if not isinstance(data, dict) or str(data.get("id")) != vacancy_id:
                raise ValueError()
            description = DescriptionText()
            description.feed(data.get("description") or "")
            description.close()
            description = description.text()
            if not description:
                raise ApplicationError("VACANCY_URL_NO_DESCRIPTION",
                                       "В карточке нет доступного описания. Вставьте текст вакансии.", 422)
            skills = ", ".join(item["name"] for item in data.get("key_skills") or [] if item.get("name"))
            return vacancy_record(
                "url", vacancy_id, vacancy_id, data.get("name"), (data.get("employer") or {}).get("name"),
                f"https://{host}/vacancy/{vacancy_id}", {"description": description, "key_skills": skills},
                experience=(data.get("experience") or {}).get("id"),
            )
        except HTTPError as error:
            reason = {
                403: "hh ограничил доступ к карточке.",
                404: "Вакансия удалена или недоступна.",
                429: "hh ограничил число запросов.",
            }.get(error.code, "hh не вернул карточку вакансии.")
            raise ApplicationError("VACANCY_URL_UNAVAILABLE", f"{reason} Вставьте текст вакансии.", 422) from error
        except (URLError, OSError, http.client.HTTPException, ValueError, TypeError, AttributeError) as error:
            raise ApplicationError("VACANCY_URL_UNAVAILABLE",
                                   "Не удалось прочитать карточку hh. Вставьте текст вакансии.", 422) from error
