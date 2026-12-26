"""Приёмка сбора на чистом локальном стенде с подменённым источником работодателя.

Для проверки доступности страниц без изменений используйте --probe-only.
Полный сценарий требует трёх вымышленных резюме и смены описания при повторе.
"""

import argparse
from datetime import datetime, timezone
import json
from pathlib import Path
import re
from urllib.parse import urlsplit
from zipfile import ZipFile

from playwright.sync_api import expect, sync_playwright


VIEWPORT = {"width": 1440, "height": 930}
MOBILE = {"width": 390, "height": 844}
PAGES = {"/resume-collection": "Сбор резюме", "/resume-catalog": "Резюме и выборки"}
QUERY = "node.js разработчик"
JOB = "Приёмка Node.js"
MANUAL = "Проверка состава"
DYNAMIC = "Фоновые задачи"
FIRST = "Backend-разработчик Node.js"
SECOND = "Разработчик сервисов на Node.js"
PARTIAL = "Инженер-программист Node.js"
ORIGINAL = "Поддерживаю сервис доставки."
ADDITION = "Настроил фоновые задачи."
CONTACT = "check@example.invalid"


def button(scope, name):
    return scope.get_by_role("button", name=name, exact=True)


def row(page, title):
    return page.get_by_role("row").filter(has_text=title)


def capture(page, directory, name):
    page.evaluate("document.fonts.ready")
    page.screenshot(path=directory / f"{name}.actual.png", animations="disabled")
    assert page.evaluate("document.documentElement.scrollWidth <= innerWidth"), (
        f"Горизонтальная прокрутка страницы на кадре {name}"
    )


def probe(page, report):
    missing = []
    for path, heading in PAGES.items():
        response = page.goto(path)
        assert response is not None and response.status < 500, f"Стенд не отвечает на {path}"
        try:
            expect(page.get_by_role("heading", name=heading, exact=True)).to_be_visible()
        except AssertionError:
            missing.append(path)
        report["actual"][path] = {
            "http_status": response.status,
            "heading_visible": path not in missing,
            "scripts": page.locator("script[src]").evaluate_all(
                "scripts => scripts.map(s => new URL(s.src).pathname)"
            ),
        }
    assert not missing, "Не найдены разделы " + ", ".join(missing)


def preview(panel):
    panel.get_by_role("textbox", name="Поисковый запрос", exact=True).fill(QUERY)
    expect(panel).to_contain_text(re.compile(r"Найдено\s*5\b"), timeout=15_000)
    expect(panel).to_contain_text(re.compile(r"Доступно\s*3\b", re.I))


def launch(page, directory):
    page.goto("/resume-collection")
    button(page, "Разовый сбор").click()
    panel = page.get_by_role("dialog")
    preview(panel)
    for title in ("Расширенный поиск", "Опыт и специализация", "Условия работы",
                  "Навыки, языки и образование"):
        expect(panel.get_by_text(title, exact=True)).to_be_visible()
    region = panel.get_by_role("combobox", name="Регион", exact=True)
    region.select_option(label="Москва")
    expect(region.locator("option:checked")).to_have_text("Москва")
    button(panel, "Сбросить фильтры").click()
    expect(region.locator("option:checked")).to_have_text("Все регионы")
    preview(panel)
    capture(page, directory, "one-off")
    panel.get_by_role("button", name=re.compile(r"^Собрать 3 резюме")).click()
    open_results(page, "Разовый")
    expect(row(page, FIRST)).to_be_visible()
    expect(row(page, SECOND)).to_be_visible()
    expect(row(page, PARTIAL)).to_be_visible()


def open_results(page, source):
    panel = page.get_by_role("dialog", name="Запуск сбора")
    expect(panel).to_be_visible()
    button(panel, "Закрыть").click()
    history = row(page, source).filter(has_text=re.compile(r"Заверш[её]н"))
    expect(history).to_be_visible(timeout=60_000)
    expect(history).to_contain_text(re.compile(r"3\s*из\s*3"))
    history.get_by_text("К резюме", exact=True).click()
    expect(page).to_have_url(re.compile(r"/resume-catalog(?:\?|$)"))


def second_run(page, directory):
    page.goto("/resume-collection")
    button(page, "Новое задание").click()
    panel = page.get_by_role("dialog")
    panel.get_by_label("Название задания", exact=True).fill(JOB)
    preview(panel)
    panel.get_by_label("Периодичность", exact=True).select_option(label="Ежедневно")
    time = panel.get_by_label("Время", exact=True)
    time.fill("09:15")
    capture(page, directory, "schedule")
    button(panel, "Сохранить задание").click()
    job = row(page, JOB).filter(has=button(page, "Запустить сейчас"))
    expect(job).to_contain_text("09:15")
    button(job, JOB).click()
    expect(time).to_have_value("09:15")
    time.fill("09:30")
    button(panel, "Сохранить задание").click()
    expect(job).to_contain_text("09:30")
    page.reload()
    expect(job).to_contain_text("09:30")
    button(job, "Запустить сейчас").click()
    open_results(page, "Вручную")
    button(row(page, FIRST), FIRST).click()
    versions = page.get_by_label("История версий", exact=True)
    expect(versions).to_have_value("2")
    expect(page.get_by_text(ADDITION, exact=False).first).to_be_visible()
    versions.select_option("1")
    expect(page.get_by_text(ADDITION, exact=False)).to_have_count(0)
    expect(page.get_by_text(ORIGINAL, exact=False).first).to_be_visible()
    versions.select_option("2")
    expect(page.get_by_text(ADDITION, exact=False).first).to_be_visible()
    capture(page, directory, "catalog")
    page.goto("/resume-collection")
    expect(row(page, JOB).filter(has=button(page, "Запустить сейчас"))).to_contain_text("09:30")
    capture(page, directory, "jobs")


def save_selection(page, name, kind):
    button(page, "Создать выборку").click()
    dialog = page.get_by_role("dialog")
    dialog.get_by_role("textbox", name="Название").fill(name)
    dialog.get_by_role("radio", name=kind).check()
    button(dialog, "Создать выборку").click()
    expect(dialog).to_be_hidden()


def make_selections(page):
    page.goto("/resume-catalog")
    button(row(page, FIRST), FIRST).click()
    expect(page.get_by_text(ORIGINAL, exact=False).first).to_be_visible()
    expect(page.get_by_text(ADDITION, exact=False)).to_have_count(0)
    expect(page.get_by_text(CONTACT, exact=False)).to_have_count(0)
    source = page.get_by_role("link", name=re.compile("hh.ru"))
    expect(source).to_have_attribute("href", re.compile(r"^https://(?:[\w-]+\.)?hh\.ru/resume/[\w-]+$"))
    row(page, SECOND).get_by_role("checkbox").check()
    expect(row(page, FIRST).get_by_role("checkbox")).not_to_be_checked()
    expect(page.get_by_text(ORIGINAL, exact=False).first).to_be_visible()
    save_selection(page, MANUAL, "Ручная")
    page.goto("/resume-catalog")
    expect(row(page, FIRST)).to_be_visible()
    page.get_by_label("Поиск по тексту").fill("фоновые")
    expect(row(page, FIRST)).to_have_count(0)
    expect(row(page, SECOND)).to_have_count(0)
    expect(row(page, PARTIAL)).to_have_count(0)
    save_selection(page, DYNAMIC, "Динамическая")


def check_selections(page):
    for name, included, excluded in ((DYNAMIC, FIRST, SECOND), (MANUAL, SECOND, FIRST)):
        page.goto("/resume-catalog")
        page.get_by_text("Мои выборки", exact=True).click()
        button(page, name).click()
        expect(row(page, included)).to_be_visible()
        expect(row(page, excluded)).to_have_count(0)
        expect(row(page, PARTIAL)).to_have_count(0)
    button(page, "Выгрузить").first.click()
    dialog = page.get_by_role("dialog")
    dialog.get_by_role("radio", name=re.compile(r"Выборка.*" + MANUAL)).check()
    expect(dialog).to_contain_text(re.compile(r"В архиве\s*1 резюме"))
    button(dialog, "Отмена").click()


def verify_zip(path, include_partial):
    with ZipFile(path) as archive:
        assert archive.testzip() is None
        records = [json.loads(line) for line in archive.read("resumes.jsonl").decode().splitlines()]
        by_title = {item["resume"]["title"]: item for item in records}
        titles = {FIRST, SECOND, PARTIAL} if include_partial else {FIRST, SECOND}
        assert set(by_title) == titles and len(records) == len(titles)
        names = [entry.filename for entry in archive.infolist() if not entry.is_dir()]
        expected = ["resumes.jsonl"]
        for title, record in by_title.items():
            assert record["complete"] is (title != PARTIAL)
            assert set(record) == {"key", "complete", "source", "resume"}
            assert re.fullmatch(r"\d{5}", record["key"])
            filename = f"markdown/{record['key']}.md"
            expected.append(filename)
            markdown = archive.read(filename).decode()
            assert title in markdown
            assert isinstance(record["resume"]["experience"], list)
            assert isinstance(record["resume"]["skills"], list)
            payload = markdown + json.dumps(record, ensure_ascii=False)
            assert CONTACT not in payload and JOB not in payload and MANUAL not in payload
            assert not {"id", "url", "resume_id", "source_id"} & record["source"].keys()
            assert "/resume/" not in payload
            if title == FIRST:
                work = record["resume"]["experience"][0]
                assert work["company"] == "Пример Логистика"
                for text in (ORIGINAL, ADDITION):
                    assert text in work["description"] and text in markdown
        assert len(set(expected)) == len(expected) and sorted(names) == sorted(expected)


def exercise_export(page, directory):
    page.goto("/resume-catalog")
    for title in (FIRST, SECOND):
        row(page, title).get_by_role("checkbox").check()
    button(page, "Выгрузить").first.click()
    dialog = page.get_by_role("dialog", name="Выгрузка резюме")
    for label, count in (("Выделенные резюме", 2), ("Результат фильтрации", 3), ("Весь каталог", 3)):
        dialog.get_by_role("radio", name=re.compile(rf"{label}.*\b{count}\b")).check()
    for include_partial, name in ((False, "complete"), (True, "including-partial")):
        if include_partial:
            button(page, "Выгрузить").first.click()
            dialog.get_by_role("radio", name=re.compile(r"Весь каталог.*3")).check()
        dialog.get_by_role("checkbox", name="Markdown").check()
        dialog.get_by_role("checkbox", name="JSONL").check()
        expect(dialog.get_by_role("checkbox", name=re.compile("Добавить ссылки"))).not_to_be_checked()
        partial = dialog.get_by_role("checkbox", name=re.compile("Включить неполные"))
        expect(partial).not_to_be_checked()
        if include_partial:
            partial.check()
        expect(dialog).to_contain_text(re.compile(rf"В архиве\s*{2 + include_partial} резюме"))
        expect(dialog).to_contain_text(re.compile(r"неполных\s*1", re.I))
        capture(page, directory, "export" if not include_partial else "export-partial")
        with page.expect_download() as downloaded:
            button(dialog, "Скачать ZIP").click()
        assert downloaded.value.suggested_filename.endswith(".zip")
        path = directory / f"{name}.zip"
        downloaded.value.save_as(path)
        verify_zip(path, include_partial)
        page.reload()


def exercise_mobile(page, directory):
    page.set_viewport_size(MOBILE)
    page.goto("/resume-catalog")
    button(row(page, FIRST), FIRST).click()
    panel = page.get_by_role("dialog")
    expect(panel).to_contain_text(ADDITION)
    box = panel.bounding_box()
    assert box and box["width"] >= MOBILE["width"] * 0.95
    capture(page, directory, "mobile")


def run(page, directory, report):
    for endpoint, key, value in (("/health/ready", "ready", True), ("/api/storage", "backend", "postgres")):
        response = page.request.get(endpoint, max_redirects=0)
        assert response.ok and response.json()[key] == value, f"Стенд не готов по {endpoint}"
    probe(page, report)
    if report["probe_only"]:
        return
    for scenario, action in (
        ("Разовый сбор", lambda: launch(page, directory)),
        ("Создание выборок", lambda: make_selections(page)),
        ("Расписание, повторный сбор и версии", lambda: second_run(page, directory)),
        ("Состав выборок", lambda: check_selections(page)),
        ("Состав двух архивов", lambda: exercise_export(page, directory)),
        ("Просмотр на телефоне", lambda: exercise_mobile(page, directory)),
    ):
        report["actual"][scenario] = "не завершён"
        action()
        report["actual"][scenario] = "пройден"


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--base-url", "--url", required=True, help="Адрес локального стенда")
    parser.add_argument("--artifacts", required=True, type=Path, help="Новый каталог прогона")
    parser.add_argument("--build-id", required=True, help="Идентификатор проверяемой сборки")
    parser.add_argument("--probe-only", action="store_true", help="Только доступность разделов")
    args = parser.parse_args()
    origin = urlsplit(args.base_url)
    if origin.hostname not in {"127.0.0.1", "localhost", "::1"} or origin.scheme not in {"http", "https"}:
        parser.error("Нужен локальный стенд")
    if origin.port == 11180 and not args.probe_only:
        parser.error("На рабочем порту разрешена только проверка --probe-only")
    directory = args.artifacts
    directory.mkdir(parents=True, exist_ok=True)
    if any(directory.iterdir()):
        parser.error("Укажите пустой каталог для нового прогона")
    report = {
        "task": "resume-collection", "build_id": args.build_id, "kind": "browser",
        "started_at": datetime.now(timezone.utc).isoformat(), "base_url": args.base_url,
        "probe_only": args.probe_only, "viewport": VIEWPORT, "locale": "ru-RU",
        "expected": dict(PAGES), "actual": {}, "result": "failed",
    }
    if not args.probe_only:
        report.update(mobile_viewport=MOBILE, fixture={"query": QUERY, "titles": [FIRST, SECOND, PARTIAL]})
        report["expected"].update(catalog=3, complete=2, incomplete=1, versions=2, archives=2)
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch()
        report["browser"] = f"Chromium {browser.version}"
        context = browser.new_context(base_url=args.base_url, viewport=VIEWPORT, locale="ru-RU",
                                      timezone_id="Europe/Moscow", service_workers="block")

        def restrict(route):
            request = route.request
            url = urlsplit(request.url)
            if (url.scheme, url.netloc) != (origin.scheme, origin.netloc):
                return route.abort()
            if args.probe_only and request.method not in {"GET", "HEAD"}:
                return route.abort()
            return route.continue_()

        context.route("**/*", restrict)
        page = context.new_page()
        try:
            run(page, directory, report)
            report["result"] = "passed"
        except Exception as error:
            report["error"] = str(error).splitlines()[0] or type(error).__name__
            if not args.probe_only and not page.is_closed():
                page.screenshot(path=directory / "failure.actual.png", animations="disabled")
            raise
        finally:
            browser.close()
            report["artifacts"] = sorted(path.name for path in directory.iterdir())
            (directory / "run.json").write_text(json.dumps(report, indent=2, ensure_ascii=False) + "\n")
            print(directory / "run.json")


if __name__ == "__main__":
    main()
