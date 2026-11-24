"""Поиск и загрузка полных карточек через официальный интерфейс hh.ru."""

from datetime import datetime, timezone
import http.client
import json
from pathlib import Path
import re
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
from urllib.request import ProxyHandler, Request, build_opener

from foundary.common import ApplicationError, canonical
from foundary.demand.infrastructure.hh import DescriptionText, NoRedirect
from foundary.runtime_logging import provider_call

PAGE_SIZE = 100
MAX_RESULTS = 2000


def published_at(value):
    if not isinstance(value, str):
        return None
    try:
        parsed = datetime.fromisoformat(value)
        return parsed.astimezone(timezone.utc).isoformat() if parsed.tzinfo else None
    except (ValueError, OverflowError):
        return None


class HhCollectionSource:
    def __init__(self, token_path, user_agent):
        self.token_path = token_path
        self.user_agent = user_agent
        self.opener = build_opener(ProxyHandler({}), NoRedirect())

    def search(self, settings):
        params = {"text": settings["query"], "period": settings["period_days"],
                  "per_page": PAGE_SIZE, "order_by": "publication_time"}
        if settings["area"]:
            params["area"] = settings["area"]
        if settings["experience"]:
            params["experience"] = settings["experience"]

        page = self._get("/vacancies", params | {"page": 0})
        try:
            found, pages = page["found"], page["pages"]
            if type(found) is not int or type(pages) is not int or found < 0 or pages < 0:
                raise TypeError()
            if found > MAX_RESULTS or pages > MAX_RESULTS // PAGE_SIZE:
                raise ApplicationError("HH_SEARCH_TOO_WIDE", "hh.ru ограничивает выдачу 2000 вакансиями. Сузьте запрос, регион или период.")
            ids = self._ids(page)
            for number in range(1, pages):
                ids.extend(self._ids(self._get("/vacancies", params | {"page": number})))
        except (KeyError, TypeError, ValueError):
            raise self._invalid_response() from None
        return list(dict.fromkeys(ids))

    @staticmethod
    def _ids(page):
        ids = [str(item["id"]) for item in page["items"]]
        if any(not re.fullmatch(r"[0-9]{1,20}", value) for value in ids):
            raise ValueError()
        return ids

    def card(self, hh_id):
        if not re.fullmatch(r"[0-9]{1,20}", hh_id):
            raise self._invalid_response()
        data = self._get(f"/vacancies/{hh_id}")
        try:
            if str(data["id"]) != hh_id or not isinstance(data["name"], str):
                raise ValueError()
            description = DescriptionText()
            description.feed(data.get("description") or "")
            description.close()
            skills = data.get("key_skills") or []
            return {
                "title": data["name"], "url": f"https://hh.ru/vacancy/{hh_id}",
                "employer": (data.get("employer") or {}).get("name"),
                "description": description.text(),
                "key_skills": ", ".join(item["name"] for item in skills if item.get("name")),
                "salary": canonical(data["salary"]) if data.get("salary") else None,
                "experience": (data.get("experience") or {}).get("id"),
                "area": (data.get("area") or {}).get("id"),
                "published_at": published_at(data.get("published_at")),
                "archived": data.get("archived") if type(data.get("archived")) is bool else None,
            }
        except (KeyError, TypeError, ValueError, AttributeError):
            raise self._invalid_response() from None

    @staticmethod
    def _invalid_response():
        return ApplicationError("HH_RESPONSE_INVALID", "hh.ru вернул неожиданный ответ.", 502)

    def _get(self, path, params=None):
        try:
            token = Path(self.token_path).read_text().strip() if self.token_path else ""
        except (OSError, UnicodeError):
            token = ""
        if not token or not self.user_agent or not re.fullmatch(r"[!-~]+", token) or not all(
            " " <= char <= "~" for char in self.user_agent
        ):
            raise ApplicationError("HH_COLLECTION_AUTH_REQUIRED", "Настройте токен и идентификатор клиента hh.ru.", 503)
        url = f"https://api.hh.ru{path}" + (f"?{urlencode(params)}" if params else "")
        request = Request(url, headers={"Authorization": f"Bearer {token}", "HH-User-Agent": self.user_agent,
                                        "Accept": "application/json"})
        with provider_call("hh") as exchange:
            try:
                with self.opener.open(request, timeout=15) as response:
                    exchange.status = response.status
                    limit = 4 * 1024 * 1024
                    raw = response.read(limit + 1)
                data = json.loads(raw) if len(raw) <= limit else None
                if not isinstance(data, dict):
                    raise self._invalid_response()
                return data
            except HTTPError as error:
                status = exchange.status = error.code
                error.close()
                code, message = {
                    401: ("HH_COLLECTION_UNAUTHORIZED", "hh.ru отклонил токен. Проверьте авторизацию."),
                    403: ("HH_COLLECTION_FORBIDDEN", "hh.ru ограничил доступ. Проверьте авторизацию и права приложения."),
                    404: ("HH_VACANCY_UNAVAILABLE", "Карточка удалена или недоступна в hh.ru."),
                    429: ("HH_COLLECTION_RATE_LIMIT", "hh.ru ограничил число запросов. Повторите запуск позже."),
                }.get(status, ("HH_COLLECTION_REQUEST_FAILED", "hh.ru отклонил запрос. Проверьте условия поиска."))
                raise ApplicationError(code, message, 503) from None
            except (URLError, OSError, http.client.HTTPException):
                raise ApplicationError("HH_COLLECTION_NETWORK", "Не удалось связаться с hh.ru. Повторите запуск.", 503) from None
            except (ValueError, RecursionError):
                raise self._invalid_response() from None
