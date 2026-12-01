"""Загрузка вакансии через публичный API hh с резервным чтением для письма."""

import http.client
from html.parser import HTMLParser
import json
from urllib.error import HTTPError, URLError
from urllib.request import HTTPRedirectHandler, Request, build_opener

from foundary.common import ApplicationError
from foundary.demand.domain.hh_link import vacancy_link
from foundary.demand.domain.workspace import vacancy_record
from foundary.runtime_logging import provider_call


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


class HhVacancyApiFailure(ApplicationError):
    pass


class HhVacancyReader:
    def __init__(self, signed_in=None):
        self.signed_in = signed_in

    def resolve(self, url):
        vacancy_id, link = vacancy_link(url)
        request = Request(f"https://api.hh.ru/vacancies/{vacancy_id}",
                          headers={"User-Agent": "foundary/0.1", "Accept": "application/json"})
        try:
            with provider_call("hh") as exchange:
                return self._read_vacancy(request, link, vacancy_id, exchange)
        except HhVacancyApiFailure:
            if self.signed_in is None:
                raise
        return self.signed_in.resolve(vacancy_id, link)

    def _read_vacancy(self, request, link, vacancy_id, exchange):
        limit = 1024 * 1024
        try:
            with build_opener(NoRedirect()).open(request, timeout=6) as response:
                exchange.status = getattr(response, "status", None)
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
                raise HhVacancyApiFailure("VACANCY_URL_NO_DESCRIPTION",
                                         "В карточке нет доступного описания. Вставьте текст вакансии.", 422)
            skills = ", ".join(item["name"] for item in data.get("key_skills") or [] if item.get("name"))
            return vacancy_record(
                "url", vacancy_id, vacancy_id, data.get("name"), (data.get("employer") or {}).get("name"),
                link, {"description": description, "key_skills": skills},
                experience=(data.get("experience") or {}).get("id"),
            )
        except HTTPError as error:
            exchange.status = error.code
            reason = {
                403: "hh ограничил доступ к карточке.",
                404: "Вакансия удалена или недоступна.",
                429: "hh ограничил число запросов.",
            }.get(error.code, "hh не вернул карточку вакансии.")
            recoverable = error.code in {401, 403} or 500 <= error.code < 600
            failure = HhVacancyApiFailure if recoverable else ApplicationError
            raise failure("VACANCY_URL_UNAVAILABLE", f"{reason} Вставьте текст вакансии.", 422) from error
        except (URLError, OSError, http.client.HTTPException, ValueError, TypeError, AttributeError) as error:
            raise HhVacancyApiFailure("VACANCY_URL_UNAVAILABLE",
                                     "Не удалось прочитать карточку hh. Вставьте текст вакансии.", 422) from error
