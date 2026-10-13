#!/usr/bin/env python3
"""Загрузка одной вакансии hh по URL: открыть страницу и извлечь поля вакансии.

Порт сборщика из cv-system (tools/vacancy/fetch.py): забрать одну вакансию по ссылке,
без пагинации, выдачи и БД. Авторизация hh переиспользуется из tools/publish/login.py —
та же сессия (storage_state) secrets/hh_session.json, вход один раз через `make hh-login`.

Требования:
  - Playwright + Chromium (tools/requirements.txt, затем `playwright install chromium`);
  - опционально валидная сессия соискателя hh (storage_state) — путь в env
    `HH_SESSION_FILE` (по умолчанию `secrets/hh_session.json` от корня репозитория).
    Без сессии публичная страница вакансии обычно читается, но hh чаще показывает
    капчу и скрывает часть полей. Интерактивный вход — `make hh-login`.

Пример:
    python3 tools/vacancy/fetch.py "https://hh.ru/vacancy/12345678" \
        -o /tmp/vacancy.json
"""

from __future__ import annotations

import argparse
import json
import logging
import os
import re
import sys
import time
from datetime import datetime

logger = logging.getLogger("vacancy.fetch")

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.abspath(os.path.join(HERE, "..", ".."))
DEFAULT_SESSION = os.path.join(ROOT, "secrets", "hh_session.json")
SESSION_FILE = os.environ.get("HH_SESSION_FILE", DEFAULT_SESSION)

# Реалистичный контекст: настоящий UA, ru-локаль, московский TZ, обычное окно —
# снижает шанс капчи на hh.
_UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/125.0.0.0 Safari/537.36"
)
_STEALTH_JS = (
    "Object.defineProperty(navigator, 'webdriver', {get: () => undefined});"
)

# Селекторы страницы вакансии hh (data-qa). У каждого поля — запасные варианты:
# hh иногда меняет вёрстку, а часть блоков может отсутствовать в конкретной вакансии.
_SEL = {
    "title": ["[data-qa='vacancy-title']", "h1[data-qa='bloko-header-1']"],
    "employer": ["[data-qa='vacancy-company-name']", "[data-qa='bloko-link'][data-qa*='company']"],
    "salary": ["[data-qa='vacancy-salary']", "[data-qa='vacancy-salary-compensation-type-net']"],
    "experience": ["[data-qa='vacancy-experience']"],
    "description": ["[data-qa='vacancy-description']"],
}


def extract_vacancy_id(url: str) -> str | None:
    """Числовой id вакансии из URL hh (.../vacancy/12345678?...)."""
    m = re.search(r"/vacancy/(\d+)", url)
    return m.group(1) if m else None


def _goto_with_retry(page, url: str, *, attempts: int = 3, backoff: float = 3.0) -> None:
    """goto с повторами: hh притормаживает ответы, одиночный goto может упасть."""
    from playwright.sync_api import TimeoutError as PWTimeout

    for attempt in range(1, attempts + 1):
        try:
            page.goto(url, wait_until="domcontentloaded")
            return
        except PWTimeout:
            if attempt == attempts:
                raise
            wait = backoff * attempt
            logger.warning("goto timeout (%d/%d) for %s, retry in %.0fs",
                           attempt, attempts, url, wait)
            time.sleep(wait)


def _check_bot_protection(page) -> bool:
    title = (page.title() or "").lower()
    content = (page.content() or "").lower()
    return "captcha" in title or "robot" in content


def _first_text(page, selectors: list[str]) -> str:
    """Текст первого найденного из списка селекторов; пусто, если ничего нет."""
    for sel in selectors:
        loc = page.locator(sel).first
        try:
            if loc.count() > 0:
                text = loc.inner_text().strip()
                if text:
                    return text
        except Exception:
            continue
    return ""


def _key_skills(page) -> list[str]:
    skills = []
    for el in page.locator("[data-qa='skills-element']").all():
        try:
            val = el.inner_text().strip()
            if val:
                skills.append(val)
        except Exception:
            continue
    return skills


def fetch_vacancy(url: str, *, session_file: str = SESSION_FILE,
                  headless: bool = True) -> dict:
    """Открывает страницу вакансии hh по URL и возвращает её поля (dict).

    Использует сохранённую сессию (storage_state), если файл существует. Поднимает
    RuntimeError при капче, TimeoutError если описание не появилось.
    """
    from playwright.sync_api import TimeoutError as PWTimeout, sync_playwright

    use_session = bool(session_file) and os.path.exists(session_file)
    if not use_session:
        logger.warning("Сессия hh не найдена (%s) — читаю без авторизации, "
                       "выше риск капчи и скрытых полей. Вход: make hh-login.", session_file)

    with sync_playwright() as p:
        browser = p.chromium.launch(
            headless=headless,
            args=[
                "--disable-blink-features=AutomationControlled",
                "--no-sandbox",
                # В Docker /dev/shm мал по умолчанию → Chromium падает; выносим в /tmp.
                "--disable-dev-shm-usage",
            ],
        )
        context = browser.new_context(
            storage_state=session_file if use_session else None,
            user_agent=_UA,
            locale="ru-RU",
            timezone_id="Europe/Moscow",
            viewport={"width": 1440, "height": 900},
        )
        context.add_init_script(_STEALTH_JS)
        page = context.new_page()
        page.set_default_timeout(30000)
        try:
            _goto_with_retry(page, url)
            if _check_bot_protection(page):
                raise RuntimeError("Bot protection triggered (captcha detected)")
            # Якорь ожидания — заголовок вакансии: он есть и у активных, и у
            # архивных вакансий. Описание берём best-effort — у архивных блок
            # `vacancy-description` может отсутствовать, это не повод падать.
            try:
                page.wait_for_selector(_SEL["title"][0], timeout=15000)
            except PWTimeout:
                page.wait_for_selector("h1", timeout=5000)

            title = _first_text(page, _SEL["title"])
            vacancy = {
                "vacancy_id": extract_vacancy_id(url),
                "url": url,
                "title": title,
                "employer": _first_text(page, _SEL["employer"]),
                "salary": _first_text(page, _SEL["salary"]),
                "experience": _first_text(page, _SEL["experience"]),
                "key_skills": _key_skills(page),
                "description": _first_text(page, _SEL["description"]),
                # Корень «архив», а не «в архиве»: hh ставит между словами
                # неразрывный пробел (\xa0), из-за которого фраза не совпадает.
                "archived": "архив" in title.lower(),
                "fetched_at": datetime.now().strftime("%Y%m%d%H%M%S"),
            }
            if not vacancy["description"]:
                logger.warning("Блок описания не найден%s — вернул поля без description.",
                               " (вакансия в архиве)" if vacancy["archived"] else "")
            logger.info("Загружена вакансия %s: %r (%s)",
                        vacancy["vacancy_id"], vacancy["title"], vacancy["employer"])
            return vacancy
        finally:
            context.close()
            browser.close()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Загрузить одну вакансию hh по URL в JSON.")
    parser.add_argument("url", help="Ссылка на страницу вакансии hh")
    parser.add_argument("-o", "--out", help="Файл для сохранения JSON "
                        "(по умолчанию — только stdout)")
    parser.add_argument("--session", default=SESSION_FILE,
                        help=f"Файл сессии hh (storage_state), по умолчанию {SESSION_FILE}")
    parser.add_argument("--no-headless", action="store_true",
                        help="Показать окно браузера (для отладки/логина)")
    args = parser.parse_args(argv)

    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s",
                        stream=sys.stderr)

    try:
        vacancy = fetch_vacancy(args.url, session_file=args.session,
                                headless=not args.no_headless)
    except Exception as e:
        logger.error("Не удалось загрузить вакансию: %s", e)
        return 1

    payload = json.dumps(vacancy, ensure_ascii=False, indent=2)
    if args.out:
        os.makedirs(os.path.dirname(os.path.abspath(args.out)), exist_ok=True)
        with open(args.out, "w", encoding="utf-8") as fh:
            fh.write(payload + "\n")
        logger.info("Сохранено: %s", args.out)
    print(payload)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
