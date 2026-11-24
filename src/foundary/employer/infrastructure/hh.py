"""Операции hh через сессию соискателя в браузере с безопасным представлением ответа."""

from contextlib import ExitStack, contextmanager, suppress
from pathlib import Path
from shutil import which
from urllib.parse import parse_qs, urljoin, urlsplit

from foundary.common import ApplicationError
from foundary.employer.domain.publication import target_id
from foundary.runtime_logging import provider_call

SITE = "https://hh.ru"
RESUMES = SITE + "/applicant/resumes"
TIMEOUT = 15_000
SAFE_ATTRIBUTES = ("hasPublicVisibility", "isSearchable", "canPublishOrUpdate", "percent")


def no_session():
    return ApplicationError("HH_LOGIN_REQUIRED", "Войдите в hh как соискатель и подключите браузерную сессию.", 409)


def unavailable():
    return ApplicationError("HH_UNAVAILABLE", "Не удалось проверить сессию hh. Повторите проверку позже.", 503)


def resume_link(href, target):
    url = urlsplit(urljoin(RESUMES, href))
    return url.netloc == "hh.ru" and (
        url.path == f"/resume/{target}" or
        url.path.startswith("/applicant/resume/") and parse_qs(url.query).get("resume") == [target]
    )


def quiet_close(close):
    with suppress(Exception):
        close()


class HhBrowser:
    def __init__(self, session_file):
        self.session_file = Path(session_file).expanduser() if session_file else None

    def readiness(self):
        try:
            with self.authorize():
                return {"ready": True, "code": "READY", "message": "Сессия соискателя hh готова."}
        except ApplicationError as error:
            return {"ready": False, "code": error.code, "message": error.message}

    @contextmanager
    def authorize(self, target=None):
        if self.session_file is None or not self.session_file.is_file():
            raise no_session()
        with ExitStack() as resources:
            try:
                from playwright.sync_api import sync_playwright

                playwright = sync_playwright().start()
                resources.callback(quiet_close, playwright.stop)
                browser = playwright.chromium.launch(executable_path=which("chromium"), headless=True, timeout=TIMEOUT)
                resources.callback(quiet_close, browser.close)
                context = browser.new_context(storage_state=str(self.session_file), locale="ru-RU")
                page = context.new_page()
                cookies = self._check_session(context, page, target)
            except ApplicationError:
                raise
            except Exception:
                # Ответы и исключения браузера могут содержать сведения сессии.
                raise unavailable() from None
            yield BrowserPublication(context, cookies["_xsrf"])

    @staticmethod
    def _check_session(context, page, target):
        with provider_call("hh") as exchange:
            response = page.goto(RESUMES, wait_until="domcontentloaded", timeout=TIMEOUT)
            exchange.status = response.status if response else None
            cookies = {cookie["name"]: cookie["value"] for cookie in context.cookies(SITE)}
            location = urlsplit(page.url)
            if cookies.get("hhrole") != "applicant" or not cookies.get("_xsrf") or location.path == "/account/login":
                raise no_session()
            if not response or not response.ok or location.netloc != "hh.ru" or location.path != "/applicant/resumes":
                raise unavailable()
            if target is not None:
                target = target_id(target)
                links = page.locator("a[href]").evaluate_all("(links) => links.map(link => link.href)")
                if not any(resume_link(href, target) for href in links):
                    raise ApplicationError("HH_TARGET_UNAVAILABLE", "Резюме не найдено среди ваших резюме hh.", 404)
            return cookies


class BrowserPublication:
    def __init__(self, context, csrf):
        self.context = context
        self.csrf = csrf

    def publish(self, plan):
        fields = plan["fields"]
        updates = []
        if "title" in fields:
            updates.append(("title", {"title": [fields["title"]]}))
        if "about" in fields:
            updates.append(("about", {"skills": [fields["about"]]}))
        if plan["visibility"] == "employers":
            updates.append(("visibility", {"accessType": ["clients"]}))
        steps, state = [], {}
        for field, payload in updates:
            status, state = self._edit(plan["target"], field, payload)
            steps.append({"field": field, "status": status})
            if status != "confirmed":
                rejected = status == "rejected" and len(steps) == 1
                return {"status": "failed" if rejected else "unknown", "steps": steps, "state": state,
                        "code": "HH_REJECTED" if rejected else "HH_RESPONSE_UNKNOWN"}
        return {"status": "succeeded", "steps": steps, "state": state, "code": "HH_CONFIRMED"}

    def _edit(self, target, field, payload):
        with provider_call("hh") as exchange:
            status, state = self._edit_resume(target, field, payload, exchange)
            exchange.error_code = {"rejected": "HH_REJECTED", "unknown": "HH_RESPONSE_UNKNOWN"}.get(status)
            return status, state

    def _edit_resume(self, target, field, payload, exchange):
        path = f"/applicant/resume/edit?resume={target_id(target)}&hhtmSource=resume_partial_edit"
        headers = {"x-xsrftoken": self.csrf, "x-requested-with": "XMLHttpRequest", "accept": "application/json",
                   "origin": SITE, "referer": f"{SITE}/resume/{target}"}
        try:
            response = self.context.request.post(SITE + path, data=payload, headers=headers, timeout=TIMEOUT,
                                                 max_redirects=0, max_retries=0)
            exchange.status = response.status
            if response.status in {400, 401, 403, 404, 422}:
                return "rejected", {}
            if response.status != 200:
                return "unknown", {}
            body = response.json()
            if not isinstance(body, dict):
                return "unknown", {}
            code = body.get("@code")
            if body.get("errors") or code in {400, 403, 404, 422, "400", "403", "404", "422"}:
                return "rejected", {}
            attrs = (body.get("resume") or {}).get("_attributes") or {}
            state = {key: attrs[key] for key in SAFE_ATTRIBUTES if type(attrs.get(key)) in {bool, int}}
            if attrs.get("hash") != target or (field == "visibility" and state.get("hasPublicVisibility") is not True):
                return "unknown", state
            return "confirmed", state
        except Exception:
            return "unknown", {}
