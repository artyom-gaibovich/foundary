"""Браузерная проверка расчёта на изолированном стенде с тремя вакансиями."""

import json
from urllib.parse import urlsplit
from urllib.request import urlopen

from playwright.sync_api import expect, sync_playwright


HOST = "http://127.0.0.1:8080"
RESULT = "Найдено 3 · в выборке 3 · в расчёте 3"
VACANCIES = (
    "Пилот A — Backend-разработчик",
    "Пилот B — Frontend-разработчик",
    "Пилот C — Инженер по тестированию",
)
VIEWPORT = {"width": 1440, "height": 1000}


def main():
    with urlopen(f"{HOST}/api/storage", timeout=5) as response:
        if json.load(response)["backend"] != "postgres":
            raise RuntimeError("Прикладное хранение не переключено на PostgreSQL")

    with sync_playwright() as playwright:
        browser = playwright.chromium.launch()
        page = browser.new_page(viewport=VIEWPORT, locale="ru-RU")
        page.goto(f"{HOST}/demand")
        page.get_by_role("spinbutton", name="Предел выборки").fill("3")
        page.get_by_role("button", name="Рассчитать выборку").click()
        expect(page.get_by_text(RESULT, exact=True)).to_be_visible(timeout=30_000)
        for title in VACANCIES:
            expect(page.get_by_text(title, exact=True)).to_be_visible()
        page.evaluate("document.fonts.ready")
        page.screenshot(path="/tmp/pilot-demand.png", full_page=True, animations="disabled")
        url = urlsplit(page.url)
        print(json.dumps({
            "path": f"{url.path}?{url.query}",
            "result": RESULT,
            "browser": f"Chromium {browser.version}",
            "viewport": VIEWPORT,
            "vacancies": VACANCIES,
        }, ensure_ascii=False))
        browser.close()


if __name__ == "__main__":
    main()
