#!/usr/bin/env python3
"""Playwright-driven клиент API резюме hh: запросы из контекста браузера под сессией.

Выполняет вызовы API резюме hh не кликами по UI, а прямыми запросами через
`context.request` живого браузерного контекста: cookie сессии уходят автоматически,
а заголовок `x-xsrftoken` берётся из cookie `_xsrf`. Так клиент устойчив к антиботу
(запрос идёт из настоящего контекста) и не зависит от вёрстки форм.

Хосты:
  - шарды мастера/справочников: `resume-profile-front.hh.ru` (`/profile/shards/*`);
  - правка блоков существующего резюме: основной сайт `hh.ru` (`/applicant/resume/edit`).

Клиент выполняет только точечные запросы и не выдумывает идентификаторы: резолверы
возвращают то, что отдал справочник hh, или None.
"""

from __future__ import annotations

import logging
import os
from typing import Any
from urllib.parse import quote

logger = logging.getLogger("publish.client")

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.abspath(os.path.join(HERE, "..", ".."))
DEFAULT_SESSION = os.path.join(ROOT, "secrets", "hh_session.json")
SESSION_FILE = os.environ.get("HH_SESSION_FILE", DEFAULT_SESSION)

SHARD_HOST = "https://resume-profile-front.hh.ru"
SITE_HOST = "https://hh.ru"

_UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/125.0.0.0 Safari/537.36"
)
_STEALTH_JS = "Object.defineProperty(navigator, 'webdriver', {get: () => undefined});"


class HhClient:
    """Обёртка над живым контекстом Playwright для запросов к API резюме hh."""

    def __init__(self, *, session_file: str = SESSION_FILE, headless: bool = True,
                 timeout_ms: int | None = None):
        if not (session_file and os.path.exists(session_file)):
            raise RuntimeError(
                f"Сессия hh не найдена ({session_file}). Войди через `make hh-login` "
                "(ручной логин в окне браузера) и повтори.")
        self._session_file = session_file
        self._headless = headless
        self._timeout_ms = timeout_ms or int(os.environ.get("HH_REQUEST_TIMEOUT_MS", "60000"))
        self._pw = None
        self._browser = None
        self._context = None
        self._xsrf: str | None = None

    def __enter__(self) -> "HhClient":
        from playwright.sync_api import sync_playwright
        self._pw = sync_playwright().start()
        self._browser = self._pw.chromium.launch(
            headless=self._headless,
            args=["--disable-blink-features=AutomationControlled", "--no-sandbox",
                  "--disable-dev-shm-usage"],
        )
        self._context = self._browser.new_context(
            storage_state=self._session_file, user_agent=_UA, locale="ru-RU",
            timezone_id="Europe/Moscow", viewport={"width": 1440, "height": 900},
        )
        self._context.add_init_script(_STEALTH_JS)
        self._xsrf = self._read_cookie("_xsrf")
        role = self._read_cookie("hhrole")
        if not role or role == "anonymous":
            self.__exit__(None, None, None)
            raise RuntimeError(
                f"Сессия hh анонимна (hhrole={role!r}): вход соискателя не завершён — hh ответит "
                "«Anonymous user is not of applicant type». Выполни `make hh-login` и залогинься "
                "ДО КОНЦА (телефон/код), затем повтори с --apply.")
        if not self._xsrf:
            logger.warning("cookie _xsrf не найдена — POST-запросы, вероятно, отклонит CSRF-защита. "
                           "Обнови сессию (`make hh-login`).")
        self._warmup()
        return self

    def _warmup(self) -> None:
        """Прогреть контекст реальной навигацией на основной сайт hh.

        Антибот hh.ru (__ddg*, DDoS-Guard) заворачивает «сырой» context.request JS-челленджем —
        запрос висит до таймаута. Реальная навигация страницы проходит челлендж и ставит
        clearance-cookie, после чего context.request к hh.ru работает (проверено: GET /applicant/
        resumes — зависание без прогрева → 200 за ~1 c после). Шард resume-profile-front челленджа
        не требует, поэтому для него прогрев некритичен; при неудаче продолжаем с предупреждением.
        """
        try:
            page = self._context.new_page()
            page.goto(SITE_HOST + "/applicant/resumes", wait_until="domcontentloaded",
                      timeout=max(self._timeout_ms, 45000))
            page.close()
        except Exception as e:  # noqa: BLE001
            logger.warning("Прогрев основного сайта hh не удался (%s): запросы к hh.ru может "
                           "завернуть антибот.", e.__class__.__name__)

    def __exit__(self, *exc) -> None:
        for closer in (self._context, self._browser):
            try:
                if closer:
                    closer.close()
            except Exception:
                pass
        try:
            if self._pw:
                self._pw.stop()
        except Exception:
            pass

    def _read_cookie(self, name: str) -> str | None:
        for c in self._context.cookies():
            if c.get("name") == name:
                return c.get("value")
        return None

    def _headers(self, host: str) -> dict:
        return {
            "x-xsrftoken": self._xsrf or "",
            "x-requested-with": "XMLHttpRequest",
            "accept": "application/json",
            "origin": host,
            "referer": host + "/",
        }

    # --- Низкоуровневые запросы -------------------------------------------------

    def get_json(self, host: str, path: str) -> Any:
        try:
            resp = self._context.request.get(
                host + path, headers=self._headers(host), timeout=self._timeout_ms)
        except Exception as e:  # noqa: BLE001 — не печатаем str(e): Playwright вкладывает в него cookie
            return self._request_error("GET", host, path, e)
        return self._json(resp)

    def post_json(self, host: str, path: str, payload: dict) -> Any:
        try:
            resp = self._context.request.post(
                host + path, headers={**self._headers(host), "content-type": "application/json"},
                data=payload, timeout=self._timeout_ms)
        except Exception as e:  # noqa: BLE001 — см. выше: str(e) содержит заголовок cookie
            return self._request_error("POST", host, path, e)
        return self._json(resp)

    @staticmethod
    def _request_error(method: str, host: str, path: str, exc: Exception) -> Any:
        """Ошибка самого запроса (таймаут, обрыв) → единый ответ-ошибка без утечки сессии.

        Текст исключения Playwright содержит заголовок `cookie` со значением сессии (секрет,
        HHP-010), поэтому в лог и ответ кладём только тип исключения и путь, но не str(exc).
        """
        name = exc.__class__.__name__
        logger.warning("%s %s%s — ошибка запроса: %s", method, host, path.split("?")[0], name)
        return {"_status": None, "body": {"_error": name}}

    @staticmethod
    def _json(resp) -> Any:
        status = resp.status
        try:
            body = resp.json()
        except Exception:
            body = {"_raw": resp.text()[:500]}
        if status >= 400:
            logger.warning("hh ответил %s: %s", status, str(body)[:300])
        return {"_status": status, "body": body}

    # --- Резолверы справочников (только чтение) ---------------------------------

    def resolve_role(self, query: str) -> int | None:
        """Профессиональная роль по названию должности → professionalRole id.

        В саджесте `profession_suggestions` верхний `id` — это id самой подсказки,
        а настоящий код роли лежит во вложенном `professionalRoles[].id`.
        """
        r = self.get_json(SHARD_HOST, f"/profile/shards/profession_suggestions?query={quote(query)}")
        for it in _items(r["body"]):
            roles = it.get("professionalRoles") or []
            if roles and roles[0].get("id") is not None:
                try:
                    return int(roles[0]["id"])
                except (TypeError, ValueError):
                    continue
        return None

    def resolve_company(self, query: str) -> dict | None:
        """Работодатель из справочника hh по названию → запись саджеста (id, url, area…).

        Возвращает точное совпадение по названию, иначе первый элемент, иначе None.
        """
        path = f"/profile/shards/autosuggest/multiprefix/v2?q={quote(query)}&d=companies_RU&f=HEADHUNTER"
        r = self.get_json(SHARD_HOST, path)
        items = _items(r["body"])
        if not items:
            return None
        for it in items:
            if _norm(it.get("text")) == _norm(query):
                return it
        return items[0]

    def get_area_by_id(self, area_id: int) -> Any:
        """Проверка территории по id (справочник hh)."""
        return self.get_json(SHARD_HOST, f"/profile/shards/dictionaries/get_area_by_id?area_id={area_id}")

    # --- Пишущие запросы (вызываются оркестратором только при живом прогоне) -----

    def partial_edit(self, resume_hash: str, payload: dict) -> Any:
        """Сохранить блок существующего резюме (`/applicant/resume/edit`)."""
        path = f"/applicant/resume/edit?resume={resume_hash}&hhtmSource=resume_partial_edit"
        return self.post_json(SITE_HOST, path, payload)

    def resume_update(self, payload: dict) -> Any:
        """Сохранить резюме через мастеровский шард (`/profile/shards/resume/update`)."""
        return self.post_json(SHARD_HOST, "/profile/shards/resume/update", payload)

    def update_photo(self, payload: dict) -> Any:
        """Прикрепить фото (`/profile/shards/resume/update_resumes`)."""
        return self.post_json(SHARD_HOST, "/profile/shards/resume/update_resumes", payload)


def _items(body: Any) -> list[dict]:
    if isinstance(body, dict):
        if isinstance(body.get("items"), list):
            return body["items"]
        for v in body.values():
            if isinstance(v, list):
                return v
    if isinstance(body, list):
        return body
    return []


def _norm(s: Any) -> str:
    return (s or "").strip().lower() if isinstance(s, str) else ""
