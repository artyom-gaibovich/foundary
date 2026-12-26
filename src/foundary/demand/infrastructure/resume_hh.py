"""Чтение страниц hh.ru в отдельной браузерной сессии работодателя."""

from contextlib import contextmanager
from datetime import datetime, timezone
import re
from time import monotonic, sleep
from urllib.parse import urlencode, urlsplit

from foundary.common import ApplicationError
from foundary.demand.infrastructure.collection_hh import HhCollectionSource, PAGE_INTERVAL

SITE = "https://hh.ru"
SEARCH = "/search/resume"
RESUME_ID = re.compile(r"[a-zA-Z0-9_-]{1,100}")


def search_params(settings):
    pos = list(dict.fromkeys(settings.get("pos", [])))
    work = {"workplace_description", "workplace_organization", "workplace_position"}
    if work.issubset(pos):
        pos = [p for p in pos if p not in work] + ["workplaces"]
    params = {
        "text": [settings.get("query", "")], "pos": [",".join(pos) or "full_text"],
        "logic": [settings.get("logic") or "normal"],
        "exp_period": [settings.get("exp_period") or "all_time"],
        "exp_company_size": [settings.get("exp_company_size") or "any"],
        "ored_clusters": "true", "order_by": "relevance", "search_period": settings.get("period_days", 30),
        "items_on_page": 50,
    }
    for field, mode in (("extra", "normal"), ("exclude", "except")):
        if settings.get(field):
            for key, value in (("text", settings[field]), ("logic", mode), ("pos", "full_text"),
                               ("exp_period", "all_time"), ("exp_company_size", "any")):
                params[key].append(value)
    for key in ("area", "professional_role", "profession_experience", "filter_exp_industry",
                "employment_form", "experience", "work_format", "job_search_status", "business_trip_readiness",
                "salary_from", "salary_to", "relocation", "skill", "verified_skills", "language", "education_level"):
        value = settings.get(key)
        if value not in (None, "", []):
            params[key] = list(dict.fromkeys(value)) if isinstance(value, list) else value
    if settings.get("filter_exp_industry"):
        params["filter_exp_period"] = settings.get("filter_exp_period") or "all_time"
    if settings.get("only_with_salary"):
        params["label"] = "only_with_salary"
    if settings.get("currency_code") in ("EUR", "USD"):
        params["currency_code"] = settings["currency_code"]
    return params


def auth_error():
    return ApplicationError("HH_EMPLOYER_AUTH_REQUIRED", "Войдите как работодатель через make hh-employer-login.", 409)


def invalid():
    return ApplicationError("HH_RESUME_INVALID", "Не удалось подтвердить структуру страницы резюме hh.ru.", 502)


def employer(page):
    cookies = page.context.cookies(SITE)
    return ({c["value"] for c in cookies if c["name"] == "hhrole"} == {"employer"}
            and any(c["name"] == "hhtoken" and c["value"] for c in cookies))


class ResumeSource(HhCollectionSource):
    def __init__(self, path, verified):
        super().__init__(path)
        self.verified = verified

    @contextmanager
    def session(self):
        try:
            with self._open_page() as page:
                if not employer(page):
                    raise auth_error()
                yield ResumeSession(page, self.verified())
        except ApplicationError as error:
            if error.code == "HH_COLLECTION_AUTH_REQUIRED":
                raise auth_error() from None
            raise


class ResumeSession:
    def __init__(self, page, verified):
        self.page = page
        self.verified = verified
        self.after = 0
        self.counts = None

    def _open(self, path, params=None):
        sleep(max(0, self.after - monotonic()))
        url = SITE + path + ("?" + urlencode(params, doseq=True) if params else "")
        try:
            response = self.page.goto(url, wait_until="domcontentloaded", timeout=45000)
        except Exception:
            raise ApplicationError("HH_RESUME_NETWORK", "Не удалось загрузить страницу hh.ru.", 502) from None
        self.after = monotonic() + PAGE_INTERVAL
        loc = urlsplit(self.page.url)
        if not response or loc.scheme != "https" or not (loc.hostname == "hh.ru" or (loc.hostname or "").endswith(".hh.ru")):
            raise invalid()
        if response.status == 429 or "captcha" in loc.path or self.page.locator('input[name="captcha"]').count():
            raise ApplicationError("HH_RESUME_LIMIT", "Проверка или ограничение hh.ru. Сбор приостановлен.", 429)
        if response.status == 401 or "login" in loc.path or not employer(self.page):
            raise auth_error()
        if response.status == 403:
            raise ApplicationError("HH_RESUME_FORBIDDEN", "hh.ru ограничил доступ к резюме.", 403)
        if response.status in (404, 410) and path.startswith("/resume/"):
            raise ApplicationError("HH_RESUME_UNAVAILABLE", "Резюме недоступно.", 404)
        if not response.ok or loc.path.rstrip("/") != path:
            raise invalid()

    def _read(self, path, projection, params=None):
        self._open(path, params)
        try:
            result = self.page.evaluate("""() => {
                const state = document.getElementById('HH-Lux-InitialState')?.content?.textContent;
                return state ? (""" + projection + """)(JSON.parse(state)) : null;
            }""")
        except Exception:
            raise invalid() from None
        if not isinstance(result, dict):
            raise invalid()
        return result

    def _results(self, settings, number):
        params = search_params(settings)
        if number:
            params["page"] = number
        result = self._read(SEARCH, SEARCH_FIELDS, params)
        available, total = result.get("available"), result.get("total")
        if type(available) is not int or available < 0:
            raise invalid()
        if total is None:
            total = available
        if type(total) is not int or total < 0:
            raise invalid()
        result["total"] = max(total, available)
        return result

    def preview(self, settings):
        result = self._results(settings, 0)
        return {key: result[key] for key in ("available", "total")}

    def search(self, settings, stopped):
        ids = {}
        page = 0
        limit = None
        while not stopped():
            data = self._results(settings, page)
            if limit is None:
                self.counts = (data["total"], data["available"])
                limit = data["total"] if self.verified else data["available"]
            before = len(ids)
            for item in data["items"]:
                hh_id = item.get("hash")
                if not isinstance(hh_id, str) or not RESUME_ID.fullmatch(hh_id):
                    raise invalid()
                if len(ids) >= limit:
                    break
                ids[hh_id] = None
            following = data.get("next")
            if len(ids) == before and (data["available"] or following is not None):
                raise invalid()
            if following is None or len(ids) >= limit:
                break
            if type(following) is not int or following != page + 1:
                raise invalid()
            page = following
        return list(ids)

    def card(self, hh_id):
        if not RESUME_ID.fullmatch(hh_id):
            raise invalid()
        # Повтор работает с теми же идентификаторами даже после перезапуска.
        # 404 учитывается отдельно и никогда не заменяет полную версию.
        data = self._read("/resume/" + hh_id, CARD_FIELDS)
        if data.get("daily_limit"):
            raise ApplicationError("HH_RESUME_DAILY_LIMIT", "Дневной лимит просмотров hh.ru исчерпан.", 429)
        if data.get("hash") != hh_id or not data.get("title"):
            raise invalid()
        return as_card(data)


SEARCH_FIELDS = r"""
state => {
    const block = state.resumeSearchResult;
    if (!block?.stats || !Array.isArray(block.resumes)) return null;
    const next = block.paging?.next;
    return {
        available: block.stats.totalUngroupedResults ?? block.stats.totalResults,
        total: block.stats.normalSearchResults,
        next: next && !next.disabled ? next.page : null,
        items: block.resumes.filter(r => !r.forbidden).map(r => ({hash:r._attributes?.hash}))
    };
}
"""

# Выбираем только профессиональные разделы. Объект аккаунта и контактные поля
# остаются внутри страницы браузера и не попадают в приложение.
CARD_FIELDS = r"""
state => {
    const r = state.resume;
    if (r?.error === true && /^[1-9][0-9]*$/.test(String(r.viewLimit)) &&
        document.querySelector('[data-qa="resume-error-banner"]')) return {daily_limit:true};
    if (!r || !document.querySelector('[data-qa="resume-position"]')) return null;
    const hidden = new Set((Array.isArray(r.hiddenFields) ? r.hiddenFields : [])
        .map(f => typeof f === 'string' ? f : f?.name));
    const field = key => hidden.has(key) ? null : r[key]?.value;
    const list = key => Array.isArray(field(key)) ? field(key) : [];
    const elements = name => [...document.querySelectorAll('[data-qa="'+name+'"]')];
    const text = obj => typeof obj === 'string' ? obj : obj?.trl || obj?.title || obj?.name || obj?.string;
    const join = (...items) => items.filter(Boolean).join(' · ');
    const periods = elements('resume-experience-period');
    const jobs = list('experience');
    const complete = Array.isArray(field('experience')) &&
        (jobs.length ? elements('resume-experience-value').length === jobs.length :
         !!elements('resume-specializations').length);
    const exp = r.totalExperience;
    const advanced = list('advancedKeySkills');
    const skills = advanced.map(s=>({name:s.name,level:text(s.level)}));
    for (const s of list('keySkills')) {
        if (s.string && !skills.some(item=>item.name===s.string)) skills.push({name:s.string});
    }
    const education = e => ({year:e.year,institution:e.name,program:join(e.organization,e.result),
                              level:text(e.educationLevel) || field('educationLevel')});
    return {
        hash:r.hash,updated:r.updated, title:field('title'),region:field('area')?.title,
        complete,
        total_experience: typeof exp?.years==='number' ? (exp.years+' г. '+exp.months+' мес.') : null,
        experience:(complete ? jobs : []).map((j,i)=>({
            company:j.companyName, position:j.position, description:j.description,
            period:periods.length===jobs.length?periods[i].innerText.trim():[j.startDate,j.endDate].filter(Boolean).join(' — '),
            industry: Array.isArray(j.industries)?j.industries.map(text).filter(Boolean).join(', '):null
        })),
        specializations:list('professionalRole').map(text),
        job_search_status:r.jobSearchStatus?.[0]?.jobSearchStatus?.name,
        employment:list('employment').map(text),work_format:list('workFormats').map(text),
        salary:field('salary'),relocation:field('relocation'),business_trips:field('businessTripReadiness'),
        about:elements('resume-about-content').length ? field('skills') : null,skills,
        education:[...list('primaryEducation'),...list('elementaryEducation')].map(education),
        languages:list('language').map(s=>({name:s.title,level:s.degree})),
        courses:[...list('additionalEducation'),...list('attestationEducation')].map(s=>join(s.name,s.organization,s.result,s.year)),
        certificates:list('certificates').map(s=>join(s.title||s.name,s.year))
    };
}
"""

TITLES = {
    "active_search": "Активно ищет работу", "looking_for_offers": "Рассматривает предложения",
    "not_looking_for_job": "Не ищет работу", "has_job_offer": "Предложили работу, решает",
    "accepted_job_offer": "Вышел на новое место", "unknown": "Без статуса поиска",
    "FULL": "Постоянная работа", "PART_TIME": "Подработка", "INTERNSHIP": "Стажировка",
    "VOLUNTEER": "Волонтёрство", "REMOTE": "Удалённо", "HYBRID": "Гибрид",
    "FIELD_WORK": "Разъездная работа", "FLY_IN_FLY_OUT": "Вахта", "ON_SITE": "На месте работодателя",
    "ready": "Готов", "sometimes": "Готов к редким командировкам", "never": "Не готов",
}


def as_card(data):
    updated = data.pop("updated", None)
    if type(updated) is int:
        try:
            updated = datetime.fromtimestamp(updated / 1000, tz=timezone.utc).isoformat()
        except (ValueError, OSError, OverflowError):
            updated = None
    else:
        updated = None
    complete = data.pop("complete", False)
    data.pop("hash", None)
    for key in ("job_search_status", "business_trips"):
        if isinstance(data.get(key), str):
            data[key] = TITLES.get(data[key], data[key])
    for key in ("employment", "work_format"):
        data[key] = [TITLES.get(s, s) for s in data.get(key, []) if isinstance(s, str)]
    if not complete:
        # Не сохранять потенциально скрытые подробности частичной страницы.
        data = {k: data[k] for k in ("title", "region", "total_experience", "salary", "job_search_status")
                if k in data}
    data.setdefault("experience", [])
    data.setdefault("skills", [])
    return {"resume": data, "updated_at": updated, "complete": complete}
