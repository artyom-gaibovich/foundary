"""Чтение выдачи и карточек hh.ru в браузерной сессии соискателя."""

from contextlib import ExitStack, contextmanager, suppress
from datetime import datetime, timezone
from functools import cached_property
from pathlib import Path
import re
from shutil import which
from time import monotonic, sleep
from urllib.parse import urlencode, urlsplit

from foundary.common import ApplicationError, canonical
from foundary.demand.domain.workspace import vacancy_record
from foundary.demand.infrastructure.hh import DescriptionText
from foundary.runtime_logging import provider_call

SITE = "https://hh.ru"
SEARCH_PATH = "/search/vacancy"
TIMEOUT = 15_000
PAGE_SIZE = 100
MAX_RESULTS = 2000
PAGE_INTERVAL = 3

SEARCH_FIELDS = """
    (state) => {
        const result = state.vacancySearchResult;
        if (!result || !Array.isArray(result.vacancies)) return null;
        const next = result.paging?.next;
        return {
            found: result.totalResults,
            ids: result.vacancies.map(vacancy => vacancy?.vacancyId),
            next_page: next && !next.disabled ? next.page : null,
            search_session_id: state.searchSessionId,
        };
    }
"""

CARD_FIELDS = """
    (state) => {
        const vacancy = state.vacancyView?.vacancyFull?.vacancy;
        if (!vacancy) return null;
        const salary = vacancy.compensation;
        return {
            id: vacancy.vacancyId,
            title: vacancy.name,
            description: vacancy.description,
            employer: vacancy.company?.name,
            key_skills: vacancy.keySkills,
            salary: salary?.currencyCode ? {
                from: salary.from ?? null,
                to: salary.to ?? null,
                currency: salary.currencyCode,
                gross: salary.gross ?? null,
            } : null,
            experience: vacancy.workExperience,
            area: vacancy.area?.id,
            published_at: vacancy.publicationTimeIso,
            archived: vacancy.status?.archived,
        };
    }
"""


def published_at(value):
    if not isinstance(value, str):
        return None
    try:
        parsed = datetime.fromisoformat(value)
        return parsed.astimezone(timezone.utc).isoformat() if parsed.tzinfo else None
    except (ValueError, OverflowError):
        return None


def login_required():
    return ApplicationError("HH_COLLECTION_AUTH_REQUIRED", "Войдите в hh.ru через make hh-login и повторите запуск.", 409)


def captcha_required():
    return ApplicationError("HH_COLLECTION_CAPTCHA_REQUIRED",
                            "hh.ru запросил проверку в браузере. Выполните make hh-login, пройдите проверку и повторите запуск.", 409)


def invalid_response():
    return ApplicationError("HH_RESPONSE_INVALID", "Не удалось прочитать выдачу или карточку hh.ru. Повторите запуск.", 502)


def search_too_wide():
    return ApplicationError("HH_SEARCH_TOO_WIDE", "Сбор поддерживает до 2000 вакансий. Сузьте запрос, регион или период.")


def close_browser(browser):
    with suppress(Exception):
        browser.close()


class HhCollectionSource:
    def __init__(self, session_file):
        self.session_file = Path(session_file).expanduser() if session_file else None

    @contextmanager
    def session(self, *, preview=False):
        with ExitStack() as resources:
            yield HhCollectionSession(lambda: resources.enter_context(self._open_page()),
                                      preview=preview)

    @contextmanager
    def _open_page(self):
        if self.session_file is None or not self.session_file.is_file():
            raise login_required()
        with ExitStack() as resources:
            try:
                from playwright.sync_api import sync_playwright

                playwright = resources.enter_context(sync_playwright())
                browser = playwright.chromium.launch(executable_path=which("chromium"), headless=True, timeout=TIMEOUT)
                resources.callback(close_browser, browser)
                # Клиентские скрипты могут изменить исходное состояние страницы до чтения.
                context = browser.new_context(storage_state=str(self.session_file), locale="ru-RU",
                                              java_script_enabled=False)
                context.route("**/*", lambda route: route.continue_() if route.request.resource_type == "document"
                              else route.abort())
                page = context.new_page()
            except (OSError, ValueError, TypeError):
                raise login_required() from None
            except Exception:
                raise ApplicationError("HH_COLLECTION_BROWSER_UNAVAILABLE",
                                       "Не удалось открыть браузер сборщика. Повторите запуск.", 503) from None
            yield page


class HhSignedInVacancyReader:
    def __init__(self, source):
        self.source = source

    def resolve(self, vacancy_id, link):
        try:
            with self.source.session(preview=True) as session:
                card = session.card(vacancy_id)
        except ApplicationError as error:
            reason = {
                "HH_COLLECTION_FORBIDDEN": "hh.ru ограничил доступ к карточке в браузере соискателя.",
            }.get(error.code, error.message)
            raise ApplicationError("VACANCY_URL_UNAVAILABLE", f"{reason} Вставьте текст вакансии.") from error
        if not card["description"]:
            raise ApplicationError("VACANCY_URL_NO_DESCRIPTION",
                                   "В карточке нет доступного описания. Вставьте текст вакансии.")
        return vacancy_record(
            "url", vacancy_id, vacancy_id, card["title"], card["employer"], link,
            {"description": card["description"], "key_skills": card["key_skills"]}, experience=card["experience"],
        )


class HhCollectionSession:
    def __init__(self, open_page, *, preview=False):
        self.open_page = open_page
        self.preview = preview
        self.next_page_at = 0

    @cached_property
    def page(self):
        return self.open_page()

    def search(self, settings):
        params = {
            "text": settings["query"], "search_period": settings["period_days"],
            "items_on_page": PAGE_SIZE, "order_by": "publication_time",
        }
        for key in ("area", "experience"):
            if settings[key]:
                params[key] = settings[key]

        ids = {}
        number = 0
        while True:
            result = self._read(SEARCH_PATH, SEARCH_FIELDS, params | {"page": number})
            found, items, next_page = result.get("found"), result.get("ids"), result.get("next_page")
            if type(found) is not int or found < 0 or not isinstance(items, list):
                raise invalid_response()
            if found > MAX_RESULTS:
                raise search_too_wide()
            if not items and (found or next_page is not None):
                raise invalid_response()
            for item in items:
                vacancy_id = str(item)
                if not re.fullmatch(r"[0-9]{1,20}", vacancy_id):
                    raise invalid_response()
                ids[vacancy_id] = None
            if len(ids) > MAX_RESULTS:
                raise search_too_wide()
            if next_page is None:
                return list(ids)
            if type(next_page) is not int or next_page != number + 1 or next_page >= MAX_RESULTS // PAGE_SIZE:
                raise invalid_response()
            number = next_page
            session_id = result.get("search_session_id")
            if isinstance(session_id, str) and session_id:
                params["search_session_id"] = session_id

    def card(self, hh_id):
        if not re.fullmatch(r"[0-9]{1,20}", hh_id):
            raise invalid_response()
        path = f"/vacancy/{hh_id}"
        data = self._read(path, CARD_FIELDS)
        html = data.get("description") or ""
        skills = data.get("key_skills") or []
        if (str(data.get("id")) != hh_id or not isinstance(data.get("title"), str)
                or not isinstance(html, str) or not isinstance(skills, list)):
            raise invalid_response()
        description = DescriptionText()
        description.feed(html)
        description.close()
        return {
            "title": data["title"], "url": SITE + path, "employer": data.get("employer"),
            "description": description.text(),
            "key_skills": ", ".join(item for item in skills if isinstance(item, str)),
            "salary": canonical(data["salary"]) if data.get("salary") else None,
            "experience": data.get("experience"),
            "area": str(data["area"]) if data.get("area") is not None else None,
            "published_at": published_at(data.get("published_at")),
            "archived": data.get("archived") if type(data.get("archived")) is bool else None,
        }

    def _read(self, path, projection, params=None):
        try:
            return self._read_page(path, projection, params)
        except ApplicationError as error:
            preview_network_error = self.preview and error.code == "HH_COLLECTION_NETWORK"
            if error.code != "HH_RESPONSE_INVALID" and not preview_network_error:
                raise
        return self._read_page(path, projection, params)

    def _read_page(self, path, projection, params):
        page = self.page
        url = SITE + path + (f"?{urlencode(params)}" if params else "")
        delay = self.next_page_at - monotonic()
        if delay > 0:
            sleep(delay)
        self.next_page_at = monotonic() + PAGE_INTERVAL
        with provider_call("hh") as exchange:
            try:
                response = page.goto(url, wait_until="domcontentloaded", timeout=TIMEOUT)
                location = urlsplit(page.url)
                exchange.status = response.status if response else None
            except Exception:
                raise ApplicationError("HH_COLLECTION_NETWORK",
                                       "Не удалось открыть hh.ru. Повторите запуск.", 503) from None
            if location.path.rstrip("/") in {"/captcha", "/account/captcha"}:
                raise captcha_required()
            if exchange.status == 401 or location.path.startswith("/account/login"):
                raise login_required()
            if exchange.status == 429:
                raise ApplicationError("HH_COLLECTION_RATE_LIMIT",
                                       "hh.ru ограничил число запросов. Повторите запуск позже.", 503)
            if exchange.status == 403:
                raise ApplicationError("HH_COLLECTION_FORBIDDEN",
                                       "hh.ru ограничил доступ. Откройте hh.ru через make hh-login и повторите запуск.", 503)
            if exchange.status == 404 and path.startswith("/vacancy/"):
                raise ApplicationError("HH_VACANCY_UNAVAILABLE", "Карточка удалена или недоступна в hh.ru.", 404)
            host_is_hh = re.fullmatch(r"(?:[a-z0-9-]+\.)*hh\.ru", location.hostname or "")
            if (not response or not response.ok or location.scheme != "https" or not host_is_hh
                    or location.path.rstrip("/") != path):
                raise invalid_response()
            try:
                # Состояние содержит данные аккаунта. Из страницы возвращаются только поля вакансий.
                result = page.evaluate(f"""() => {{
                    const source = document.getElementById('HH-Lux-InitialState')?.content?.textContent;
                    const signedIn = Boolean(document.querySelector('[data-qa="mainmenu_applicantProfilePage"]'));
                    return {{ signedIn, data: source ? ({projection})(JSON.parse(source)) : null }};
                }}""")
            except Exception:
                raise invalid_response() from None
            has_data = isinstance(result["data"], dict)
            public_card = self.preview and path.startswith("/vacancy/") and has_data
            if not result["signedIn"] and not public_card:
                raise login_required()
            if not has_data:
                raise invalid_response()
            return result["data"]
