"""Приёмка экспорта частот на изолированном стенде с отдельной фикстурой."""

import argparse
from codecs import BOM_UTF8
import csv
import io
import json
from pathlib import Path
import re
from urllib.request import urlopen
from zipfile import ZipFile

from playwright.sync_api import expect, sync_playwright


VACANCIES = (
    "Пилот A — Backend-разработчик",
    "Пилот B — Frontend-разработчик",
    "Пилот C — Инженер по тестированию",
)
WORKSPACE_PROMPT = "Пилотный разбор выборки"
EXPORT_PROMPT = "Пилотный разбор для экспорта"
EXPORT_PROMPT_TEXT = "Извлеки требования для частотного экспорта."
SECTIONS = ("Ключевые навыки", "Требования", "Обязанности", "Будет плюсом")
AFTER_EXCLUSION = "Найдено 3 · в выборке 3 · в расчёте 2"


def check_csv(archive, path, header, expected_terms):
    content = archive.read(path)
    assert content.startswith(BOM_UTF8), f"{path}: ожидается UTF-8 с BOM"
    rows = csv.reader(io.StringIO(content.decode("utf-8-sig"), newline=""), strict=True)
    assert next(rows, []) == header, f"{path}: неверные заголовки"
    terms = []
    for row in rows:
        assert len(row) == len(header), f"{path}: неверное число колонок в {row}"
        assert int(row[1]) == 1, f"{path}: неверная частота по вакансиям в {row}"
        terms.append(row[0].casefold())
    assert sorted(terms) == sorted(expected_terms), f"{path}: получены термины {terms}"


def check_archive(path, sections):
    with ZipFile(path) as archive:
        files = [entry.filename for entry in archive.infolist() if not entry.is_dir()]
        skills = next((name for name in files if name.endswith("_skills/skills.csv")), "")
        match = re.fullmatch(r"([^/\\]+)_skills/skills\.csv", skills)
        assert match, f"Нет CSV навыков с общим префиксом в {files}"
        word_files = {
            f"{match[1]}_{section}/words.csv": terms for section, terms in sections.items()
        }
        assert sorted(files) == sorted([skills, *word_files]), f"Неверный состав архива {files}"
        check_csv(archive, skills, ["skill", "df", "df_pct"], ["python", "playwright"])
        for filename, terms in word_files.items():
            check_csv(archive, filename, ["word", "df", "df_pct", "tf", "tf_per_doc"], terms)


def choose_export_prompt(page, dialog):
    prompt = dialog.get_by_role("combobox", name="Промпт извлечения", exact=True)
    prompt.click()
    page.get_by_role("option", name=EXPORT_PROMPT, exact=True).click()
    expect(prompt).to_contain_text(EXPORT_PROMPT)


def save_package(page, dialog, archive):
    download_button = dialog.get_by_role("button", name="Скачать ZIP", exact=True)
    expect(download_button).to_be_enabled()
    with page.expect_download(timeout=30_000) as download_info:
        download_button.click()
    download = download_info.value
    assert download.suggested_filename.lower().endswith(".zip"), download.suggested_filename
    download.save_as(archive)


def select_export_rows(row_a, row_b, row_c):
    for row in (row_a, row_c):
        checkbox = row.get_by_role("checkbox")
        expect(checkbox).not_to_be_checked()
        checkbox.click()
        expect(checkbox).to_be_checked()
    expect(row_b.get_by_role("checkbox")).not_to_be_checked()


def exercise_export(page, base_url, artifacts, baseline):
    page.goto(f"{base_url}/demand")
    page.get_by_role("spinbutton", name="Предел выборки").fill("3")
    page.get_by_text("Поля и параметры частот", exact=True).click()
    page.get_by_role("spinbutton", name="Минимум вакансий на термин").fill("1")
    workspace_prompt = page.get_by_role(
        "combobox", name=re.compile(r"^Промпт извлечения(?:\s|$)"),
    )
    workspace_prompt.click()
    page.get_by_role("option", name=WORKSPACE_PROMPT, exact=True).click()
    page.get_by_role("button", name="Рассчитать выборку", exact=True).click()

    sample = page.get_by_role("region", name="Состав выборки")
    expect(sample.get_by_text("Найдено 3 · в выборке 3 · в расчёте 3", exact=True)).to_be_visible(
        timeout=30_000,
    )
    row_a, row_b, row_c = [
        sample.get_by_role("row").filter(has=page.get_by_role("button", name=title, exact=True))
        for title in VACANCIES
    ]
    for row in (row_a, row_b, row_c):
        expect(row).to_be_visible()
    export_button = sample.get_by_role("button", name="Экспорт частот", exact=True)
    expect(
        export_button, "RED: действие «Экспорт частот» должно быть недоступно без выбора",
    ).to_be_disabled()

    checkbox_c = row_c.get_by_role("checkbox")
    checkbox_c.click()
    expect(checkbox_c).to_be_checked()
    sample.get_by_role("button", name="Исключить из расчёта", exact=True).click()
    exclusion = page.get_by_role("dialog", name="Исключить вакансии из расчёта?", exact=True)
    exclusion.get_by_role("button", name="Исключить", exact=True).click()
    expect(exclusion).to_be_hidden()
    expect(sample.get_by_text(AFTER_EXCLUSION, exact=True)).to_be_visible(timeout=30_000)
    page.reload()
    expect(sample.get_by_text(AFTER_EXCLUSION, exact=True)).to_be_visible(timeout=30_000)
    expect(row_c.get_by_role("gridcell", name="Нет", exact=True)).to_be_visible()
    select_export_rows(row_a, row_b, row_c)
    expect(sample.get_by_text("Выбрано вакансий: 2", exact=True)).to_be_visible()
    export_button.click()
    dialog = page.get_by_role("dialog", name="Экспорт частот", exact=True)
    expect(dialog).to_be_visible()
    for section in SECTIONS:
        expect(dialog.get_by_role("checkbox", name=section, exact=True)).to_be_checked()
    for section in ("Обязанности", "Будет плюсом"):
        dialog.get_by_role("checkbox", name=section, exact=True).uncheck()

    prompt = dialog.get_by_role("combobox", name="Промпт извлечения", exact=True)
    expect(prompt).to_contain_text(WORKSPACE_PROMPT)
    expect(dialog.get_by_text(re.compile(r"\b2\s+из\s+2\b"))).to_be_visible()
    choose_export_prompt(page, dialog)
    dialog.get_by_role("button", name="Посмотреть промпт", exact=True).click()
    expect(page.get_by_text(EXPORT_PROMPT_TEXT, exact=True)).to_be_visible()
    page.keyboard.press("Escape")
    expect(page.get_by_text(EXPORT_PROMPT_TEXT, exact=True)).to_be_hidden()
    expect(dialog).to_be_visible()
    expect(dialog.get_by_text(re.compile(r"\b1\s+из\s+2\b"))).to_be_visible()

    expect(dialog.get_by_role("button", name="Скачать ZIP", exact=True)).to_be_enabled()
    page.evaluate("document.fonts.ready")
    screenshot = artifacts / "export-dialog.actual.png"
    dialog.screenshot(path=screenshot, animations="disabled")
    if baseline is not None:
        assert screenshot.read_bytes() == baseline.read_bytes(), (
            f"Скриншот диалога отличается от эталона {baseline}. Фактический кадр: {screenshot}"
        )
    archive = artifacts / "selected-vacancies.zip"
    save_package(page, dialog, archive)
    check_archive(archive, {"requirements": ["terraform"]})

    page.reload()
    expect(sample.get_by_text(AFTER_EXCLUSION, exact=True)).to_be_visible(timeout=30_000)
    expect(row_c.get_by_role("gridcell", name="Нет", exact=True)).to_be_visible()
    select_export_rows(row_a, row_b, row_c)
    export_button.click()
    expect(dialog).to_be_visible()
    for section in SECTIONS:
        expect(dialog.get_by_role("checkbox", name=section, exact=True)).to_be_checked()
    choose_export_prompt(page, dialog)
    full_archive = artifacts / "full-package.zip"
    save_package(page, dialog, full_archive)
    check_archive(full_archive, {
        "requirements": ["terraform"],
        "responsibilities": ["grafana"],
        "nice_to_have": ["prometheus"],
    })
    page.reload()
    expect(sample.get_by_text(AFTER_EXCLUSION, exact=True)).to_be_visible()
    expect(row_c.get_by_role("gridcell", name="Нет", exact=True)).to_be_visible()
    print(f"URL итоговой выборки {page.url}")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--url", default="http://127.0.0.1:8080", help="Адрес тестового стенда")
    parser.add_argument("--artifacts", type=Path, default=Path("/tmp/selected-vacancy-export"))
    local_baseline = Path(__file__).with_name("baselines") / "export-dialog.png"
    parser.add_argument("--baseline", type=Path, default=local_baseline if local_baseline.is_file() else None,
                        help="Эталон PNG для Chromium из образа Foundary")
    args = parser.parse_args()
    base_url = args.url.rstrip("/")
    with urlopen(f"{base_url}/api/storage", timeout=5) as response:
        if json.load(response)["backend"] != "postgres":
            raise RuntimeError("Прикладное хранение не переключено на PostgreSQL")
    args.artifacts.mkdir(parents=True, exist_ok=True)

    with sync_playwright() as playwright:
        browser = playwright.chromium.launch()
        try:
            page = browser.new_page(viewport={"width": 1440, "height": 1000}, locale="ru-RU")
            exercise_export(page, base_url, args.artifacts, args.baseline)
        finally:
            browser.close()
    print(f"Экспорт проверен. Артефакты сохранены в {args.artifacts}")


if __name__ == "__main__":
    main()
