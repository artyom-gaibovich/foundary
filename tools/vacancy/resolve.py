#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Единый резолвер спроса вакансии из трёх источников: hh-id, URL или текст.

Команды адаптации/разбора/письма принимают вакансию одним из трёх способов — пользователь
выбирает, что ему удобнее:

  * `id`   — строковый hh-id из домена hh.* (нужен предварительный сбор вакансии в БД);
  * `url`  — ссылка на страницу hh, загрузка браузером по сессии (tools/vacancy/fetch.py);
  * `text` — вставленный текст вакансии (описание целиком), без обращения к сети.

На выходе — единый dict спроса в форме store.vacancy_repo.read_vacancy_demand (ключи
vacancy_id/title/employer/url/experience/key_skills/requirements/responsibilities/nice_to_have),
который принимают детерминированные ядра plan_point/analyze. Для url/text структурированного
разбора на requirements/responsibilities/nice_to_have нет — описание кладётся в requirements
целиком, а key_skills берутся из тегов страницы (url) либо пусты (text); детальное разбиение
остаётся LLM-шагу агента.
"""

from __future__ import annotations

_EMPTY_DEMAND = {
    "vacancy_id": None, "title": None, "employer": None, "url": None,
    "experience": None, "key_skills": "", "requirements": "",
    "responsibilities": "", "nice_to_have": "",
}


def _demand_from_fetched(vacancy: dict) -> dict:
    """Поля страницы hh (vacancy.fetch.fetch_vacancy) → форма спроса read_vacancy_demand."""
    demand = dict(_EMPTY_DEMAND)
    demand.update({
        "vacancy_id": vacancy.get("vacancy_id"),
        "title": vacancy.get("title"),
        "employer": vacancy.get("employer"),
        "url": vacancy.get("url"),
        "experience": vacancy.get("experience"),
        # key_skills движок ждёт строкой через запятую (plan_point.split_list_field).
        "key_skills": ", ".join(vacancy.get("key_skills") or []),
        # Структурированного разбора нет — всё описание в requirements (канал 2 матчит текст).
        "requirements": vacancy.get("description") or "",
    })
    return demand


def _demand_from_text(text: str, *, title=None, employer=None) -> dict:
    """Вставленный текст вакансии → форма спроса: описание целиком в requirements."""
    demand = dict(_EMPTY_DEMAND)
    demand.update({
        "title": title,
        "employer": employer,
        "requirements": text or "",
    })
    return demand


def resolve_demand(client=None, *, vacancy_id=None, url=None, text=None,
                   title=None, employer=None, session_file=None, headless=True):
    """Вернуть (demand, source) из ровно одного источника: vacancy_id, url или text.

    - vacancy_id → store.vacancy_repo.read_vacancy_demand(client, vacancy_id) (нужен client);
      бросает LookupError, если вакансии нет в hh.*;
    - url → tools/vacancy/fetch.fetch_vacancy(url) + разбор в форму спроса;
    - text → форма спроса из вставленного текста (+ опц. title/employer).

    source — один из 'db' | 'url' | 'text'. При url архивную вакансию без описания
    отдаёт как есть (поле requirements пустое) — вызывающая сторона решает, строить ли разбор.
    """
    provided = [name for name, val in
                (("id", vacancy_id), ("url", url), ("text", text)) if val]
    if len(provided) != 1:
        raise ValueError(
            "нужен ровно один источник вакансии: vacancy_id | url | text "
            f"(указано: {', '.join(provided) or 'ничего'})")

    if vacancy_id:
        from store import vacancy_repo
        return vacancy_repo.read_vacancy_demand(client, vacancy_id), "db"

    if url:
        from vacancy.fetch import SESSION_FILE, fetch_vacancy
        try:
            vacancy = fetch_vacancy(url, session_file=session_file or SESSION_FILE, headless=headless)
        except ModuleNotFoundError as error:
            raise RuntimeError(
                f"для режима url нужен Playwright ({error}); установите: "
                "make backend-venv && ./.venv/bin/playwright install chromium") from error
        return _demand_from_fetched(vacancy), "url"

    return _demand_from_text(text, title=title, employer=employer), "text"
