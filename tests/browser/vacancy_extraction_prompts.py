"""Приёмка управления промптами и ручного извлечения на отдельном стенде."""

import argparse
from dataclasses import dataclass
import json
from pathlib import Path
import re
from urllib.parse import urljoin
from uuid import uuid4

from playwright.sync_api import expect, sync_playwright


WIDE = {"width": 1440, "height": 1000}
NARROW = {"width": 390, "height": 680}
VACANCY = "Backend Go"
VACANCY_DESCRIPTION = (
    "Обязанности: разрабатывать сервисы на Go. Требования: Go и PostgreSQL. "
    "Будет плюсом: опыт с Docker."
)
HISTORICAL_ID = 910001
HISTORICAL_NAME = "Исторический разбор Go"
HISTORICAL_TEXT = "Извлеки технические требования к вакансии Backend Go."
INITIAL_NAME = "Разбор Backend Go"
INITIAL_TEXT = "Первая редакция. Извлеки требования к языку Go."
EDITED_NAME = "Backend Go · требования и навыки"
EDITED_TEXT = "\n".join((
    "Разбери вакансию Backend Go и верни три поля по схеме извлечения.",
    "",
    "Обязанности",
    "Перечисли действия, которые кандидат будет выполнять.",
    "Используй глаголы и сохраняй названия технологий.",
    "",
    "Требования",
    "Укажи Go и PostgreSQL, если работодатель требует опыт работы с ними.",
    "Запиши каждое требование отдельной строкой.",
    "Не добавляй версии, стаж или сертификаты без указания в вакансии.",
    "",
    "Будет плюсом",
    "Приведи навыки, которые работодатель отметил как желательные.",
    "Отдельно проверь, указан ли Docker.",
    "",
    "Сохрани формулировки вакансии.",
    "Пропусти условия найма и сведения о компании.",
    "Если раздел пуст, верни null.",
    "Сделай результат пригодным для расчёта частот.",
))
HISTORICAL_SELECTION = "Авторазбор Go по историческому промпту"
EDITED_SELECTION = "Авторазбор Go по новому промпту"
CONNECTION = "Тестовое подключение"
MODEL = "acceptance-extraction"
RESULT = {
    "responsibilities": "Разрабатывать сервисы на Go",
    "requirements": "Go\nPostgreSQL",
    "nice_to_have": "Опыт с Docker",
}
SAMPLE = "Найдено 1 · в выборке 1 · в расчёте 1"
COUNT = re.compile(r"^Выбрано вакансий:\s*1$|^Выбран[ао]\s+1\s+ваканси[яйю]$")
START = "Запустить извлечение"
PROMPT_FIELD = re.compile(r"^Промпт извлечения(?:\s|$)")
MODEL_FIELD = re.compile(r"^Подключение модели(?:\s|$)")


@dataclass(frozen=True)
class FixtureNames:
    initial_prompt: str
    edited_prompt: str
    selection: str
    connection: str


def response_json(response):
    assert response.ok, f"HTTP {response.status} {response.url}: {response.text()}"
    return response.json()


def choose(page, field, option):
    field.click()
    page.get_by_role("option", name=option, exact=isinstance(option, str)).click()


def verify_prompts_tab(page, base_url):
    response = page.goto(f"{base_url}/demand")
    assert response.ok, f"HTTP {response.status} {response.url}"
    expect(page.get_by_role("button", name="Рассчитать выборку", exact=True)).to_be_visible()
    expect(
        page.get_by_role("tab", name="Промпты извлечения", exact=True),
        "В разделе «Вакансии и выборки» должна быть вкладка «Промпты извлечения»",
    ).to_be_visible(timeout=3000)


def seed_stand(page, base_url, model_endpoint):
    request = page.request
    assert response_json(request.get(f"{base_url}/health/ready"))["ready"] is True
    assert response_json(request.get(f"{base_url}/api/storage"))["backend"] == "postgres"
    catalog = response_json(request.get(f"{base_url}/api/demand/catalog"))["prompts"]
    assert any(item["id"] == HISTORICAL_ID and item["name"] == HISTORICAL_NAME for item in catalog), (
        "Загрузите fixtures/vacancy-extraction-prompts.sql в отдельный ClickHouse"
    )
    selection_url = f"{base_url}/api/demand/selections"
    selections = response_json(request.get(selection_url))["selections"]
    existing = next((item for item in selections if item["name"] == HISTORICAL_SELECTION), None)
    if existing is None:
        historical = response_json(request.post(selection_url, data={
            "name": HISTORICAL_SELECTION, "search_query": VACANCY, "limit": 1,
            "prompt_id": HISTORICAL_ID, "auto_extract": True,
        }))
    else:
        historical = response_json(request.get(f"{selection_url}/{existing['selection_id']}"))
        assert historical["body"]["auto_extract"] is True
        assert historical["body"]["filters"]["prompt_id"] == HISTORICAL_ID

    connection_url = f"{base_url}/api/connections"
    connections = response_json(request.get(connection_url))["connections"]
    connection = next((item for item in connections if item["model"] == MODEL and item["endpoint"] == model_endpoint), None)
    suffix = f" · {uuid4().hex[:6]}"

    def available(name, rows):
        return name + suffix if any(row["name"] == name for row in rows) else name

    if connection is None:
        connection = response_json(request.post(connection_url, data={
            "name": available(CONNECTION, connections), "adapter_type": "openai_compatible_chat",
            "model": MODEL, "endpoint": model_endpoint,
        }))
    names = FixtureNames(
        available(INITIAL_NAME, catalog), available(EDITED_NAME, catalog),
        available(EDITED_SELECTION, selections), connection["name"],
    )
    return historical, connection, names


def select_vacancy(page):
    sample = page.get_by_role("region", name="Состав выборки", exact=True)
    expect(sample.get_by_text(SAMPLE, exact=True)).to_be_visible(timeout=30_000)
    title = page.get_by_role("button", name=VACANCY, exact=True)
    row = sample.get_by_role("row").filter(has=title)
    checkbox = row.get_by_role("checkbox")
    expect(checkbox).to_be_visible()
    expect(checkbox).not_to_be_checked()
    checkbox.click()
    expect(checkbox).to_be_checked()
    return sample, checkbox


def open_catalog(page):
    page.get_by_role("tab", name="Промпты извлечения", exact=True).click()


def open_workspace(page):
    page.get_by_role("tab", name="Выборки", exact=True).click()


def open_prompt(page, name, instruction):
    page.get_by_role("button", name=name, exact=True).click()
    expect(page.get_by_text(instruction, exact=True)).to_be_visible()


def save_prompt(page, name, instruction):
    page.get_by_role("textbox", name="Название", exact=True).fill(name)
    page.get_by_role("textbox", name="Текст промпта", exact=True).fill(instruction)
    page.get_by_role("button", name="Сохранить", exact=True).click()
    expect(page.get_by_role("textbox", name="Текст промпта", exact=True)).to_be_hidden()


def prompt_id(page, base_url, name):
    catalog = response_json(page.request.get(f"{base_url}/api/demand/catalog"))["prompts"]
    matches = [prompt["id"] for prompt in catalog if prompt["name"] == name]
    assert len(matches) == 1, f"Ожидался один активный промпт «{name}», получены {matches}"
    return matches[0]


def create_and_edit_prompt(page, base_url, checkbox, names, artifacts):
    open_catalog(page)
    open_prompt(page, HISTORICAL_NAME, HISTORICAL_TEXT)
    page.get_by_role("button", name="Добавить промпт", exact=True).click()
    save_prompt(page, names.initial_prompt, INITIAL_TEXT)
    created_id = prompt_id(page, base_url, names.initial_prompt)
    assert created_id != HISTORICAL_ID
    settings_page, bound = bind_prompt(page, base_url, names)

    open_prompt(page, names.initial_prompt, INITIAL_TEXT)
    page.get_by_role("button", name="Редактировать", exact=True).click()
    expect(page.get_by_role("textbox", name="Название", exact=True)).to_have_value(names.initial_prompt)
    expect(page.get_by_role("textbox", name="Текст промпта", exact=True)).to_have_value(INITIAL_TEXT)
    save_prompt(page, names.edited_prompt, EDITED_TEXT)
    expect(page.get_by_role("button", name=names.edited_prompt, exact=True)).to_be_visible()
    expect(page.get_by_text(EDITED_TEXT, exact=True)).to_be_visible()
    page.evaluate("document.fonts.ready")
    page.screenshot(path=artifacts / "prompt-catalog.png", animations="disabled")
    assert prompt_id(page, base_url, names.edited_prompt) == created_id, "Редактирование изменило идентификатор промпта"
    selection_url = f"{base_url}/api/demand/selections/{bound['selection_id']}"
    assert response_json(settings_page.request.get(selection_url))["body"] == bound["body"]

    saved = page.context.new_page()
    saved.goto(f"{base_url}/demand")
    open_catalog(saved)
    open_prompt(saved, names.edited_prompt, EDITED_TEXT)
    saved.reload()
    open_catalog(saved)
    open_prompt(saved, names.edited_prompt, EDITED_TEXT)
    saved.close()

    open_workspace(page)
    expect(checkbox).to_be_checked()
    return created_id, settings_page, bound


def manual_dialog(page, sample):
    sample.get_by_role("button", name=START, exact=True).click()
    dialog = page.get_by_role("dialog", name="Извлечение из вакансий", exact=True)
    expect(dialog).to_be_visible()
    expect(dialog.get_by_text(COUNT)).to_be_visible()
    return dialog


def configure_dialog(page, dialog, names):
    prompt = dialog.get_by_role("combobox", name=PROMPT_FIELD)
    model = dialog.get_by_role("combobox", name=MODEL_FIELD)
    choose(page, prompt, names.edited_prompt)
    model_label = re.compile(rf"^{re.escape(names.connection)}(?:\s*·\s*{MODEL})?$")
    choose(page, model, model_label)
    expect(prompt).to_contain_text(names.edited_prompt)
    expect(model).to_contain_text(names.connection)
    expect(dialog.get_by_role("button", name=START, exact=True)).to_be_enabled()
    return prompt, model


def capture_dialog(page, dialog, artifacts, viewport, name):
    actions = [dialog.get_by_role("button", name=label, exact=True) for label in ("Отмена", START)]
    for action in actions:
        expect(action).to_be_in_viewport(ratio=0.99)
    dialog_box = dialog.bounding_box()
    assert dialog_box, "Диалог извлечения не отображается"
    assert dialog_box["x"] >= 0 and round(dialog_box["x"] + dialog_box["width"]) <= viewport["width"], (
        f"Диалог выходит за ширину окна {viewport}: {dialog_box}"
    )
    page.evaluate("document.fonts.ready")
    page.screenshot(path=artifacts / name, animations="disabled")


def expect_scrollable_preview(preview):
    assert preview.evaluate("""node => {
      for (let element = node; element; element = element.parentElement) {
        if (element.scrollHeight > element.clientHeight + 1 &&
            ['auto', 'scroll'].includes(getComputedStyle(element).overflowY)) return true;
        if (element.getAttribute('role') === 'dialog') break;
      }
      return false;
    }"""), "В узком диалоге длинный текст промпта должен прокручиваться внутри"


def focus_using_tab(page, button):
    for _ in range(20):
        if button.evaluate("element => element === document.activeElement"):
            return
        page.keyboard.press("Tab")
    raise AssertionError(f"Кнопка «{button.inner_text()}» недоступна с клавиатуры")


def check_layout_and_start(page, sample, history_url, artifacts, names):
    dialog = manual_dialog(page, sample)
    prompt, model = configure_dialog(page, dialog, names)
    count_box = dialog.get_by_text(COUNT).bounding_box()
    assert count_box["y"] < prompt.bounding_box()["y"] < model.bounding_box()["y"], (
        "Ожидается порядок: количество вакансий, промпт, подключение"
    )
    capture_dialog(page, dialog, artifacts, WIDE, "extraction-wide.png")
    cancel = dialog.get_by_role("button", name="Отмена", exact=True)
    focus_using_tab(page, cancel)
    page.keyboard.press("Enter")
    expect(dialog).to_be_hidden()
    launcher = sample.get_by_role("button", name=START, exact=True)
    expect(launcher).to_be_focused()

    page.set_viewport_size(NARROW)
    dialog = manual_dialog(page, sample)
    configure_dialog(page, dialog, names)
    dialog.get_by_role("button", name="Посмотреть текст промпта", exact=True).press("Enter")
    preview = dialog.get_by_text(EDITED_TEXT, exact=True)
    expect(preview).to_be_visible()
    expect_scrollable_preview(preview)
    capture_dialog(page, dialog, artifacts, NARROW, "extraction-narrow.png")
    focus_using_tab(page, dialog.get_by_role("button", name=START, exact=True))
    with page.expect_response(lambda response: response.url == history_url and response.request.method == "POST") as queued:
        page.keyboard.press("Enter")
    run = response_json(queued.value)
    expect(dialog).to_be_hidden()
    page.set_viewport_size(WIDE)
    details = page.get_by_role("dialog", name="Запуск извлечения", exact=True)
    expect(details.get_by_role("status")).to_have_text("Завершено · 1 из 1 · сохранено 1", timeout=60_000)
    expect(details.get_by_text(re.compile(r"Извлечение сохранено$"))).to_be_visible()
    details.get_by_role("button", name="Закрыть", exact=True).click()
    return run["run_id"]


def ensure_delivered(page, model_url, previous_requests):
    requests = response_json(page.request.get(f"{model_url}/requests"))["requests"][previous_requests:]
    assert len(requests) == 1, f"Ожидался один вызов модели, получено {len(requests)}"
    assert requests[0]["model"] == MODEL
    [message] = [message for message in requests[0]["messages"] if message["role"] == "user"]
    delivered = json.loads(message["content"])
    assert delivered == {
        "instruction": EDITED_TEXT,
        "vacancy": {"title": VACANCY, "description": VACANCY_DESCRIPTION, "key_skills": "Go, PostgreSQL, Docker"},
    }, "Модель получила другие входные данные вместо подтверждённой редакции и выделенной вакансии"
    return delivered


def show_published_result(page, created_id, name):
    page.get_by_role("button", name=VACANCY, exact=True).click()
    details = page.get_by_role("dialog", name=VACANCY, exact=True)
    expect(details.get_by_text(re.compile(rf"промпт {created_id} · {re.escape(name)}"))).to_be_visible()
    for text in RESULT.values():
        expect(details.get_by_text(text, exact=True)).to_be_visible()
    details.get_by_role("button", name="Закрыть", exact=True).click()


def bind_prompt(page, base_url, names):
    settings_page = page.context.new_page()
    settings_page.goto(f"{base_url}/demand")
    settings = settings_page.get_by_role("region", name="Настройки отбора", exact=True)
    settings.get_by_role("textbox", name="Имя настройки", exact=True).fill(names.selection)
    settings_page.get_by_role("textbox", name="Название и ключевые навыки", exact=True).fill(VACANCY)
    choose(settings_page, settings_page.get_by_role("combobox", name=PROMPT_FIELD), names.initial_prompt)
    settings.get_by_role("checkbox", name="Авторазбор при сборе вакансий", exact=True).check()
    with settings_page.expect_response(
        lambda response: response.url == f"{base_url}/api/demand/selections" and response.request.method == "POST",
    ) as saved:
        settings.get_by_role("button", name="Сохранить настройки", exact=True).click()
    return settings_page, response_json(saved.value)


def delete_prompt(page, artifacts, names):
    open_catalog(page)
    page.get_by_role("button", name=names.edited_prompt, exact=True).click()
    page.get_by_role("button", name="Удалить промпт", exact=True).click()
    confirmation = page.get_by_role("dialog", name="Удаление промпта", exact=True)
    bindings = confirmation.get_by_role("listitem")
    expect(bindings.filter(has_text=names.selection)).to_be_visible()
    expect(bindings.filter(has_text=HISTORICAL_SELECTION)).to_have_count(0)
    expect(confirmation.get_by_text(re.compile(r"авторазбор.+отключ", re.IGNORECASE))).to_be_visible()
    page.evaluate("document.fonts.ready")
    page.screenshot(path=artifacts / "delete-linked-prompt.png", animations="disabled")
    confirmation.get_by_role("button", name="Удалить промпт", exact=True).click()
    expect(confirmation).to_be_hidden()
    expect(page.get_by_role("button", name=names.edited_prompt, exact=True)).to_have_count(0)
    expect(page.get_by_role("button", name=HISTORICAL_NAME, exact=True)).to_be_visible()


def check_after_deletion(settings_page, base_url, bound, historical, created_id):
    settings_page.goto(f"{base_url}/demand?selection={bound['selection_id']}")
    settings = settings_page.get_by_role("region", name="Настройки отбора", exact=True)
    expect(settings.get_by_role("textbox", name="Имя настройки", exact=True)).to_have_value(bound["name"])
    expect(settings.get_by_role("checkbox", name="Авторазбор при сборе вакансий", exact=True)).not_to_be_checked()
    endpoint = f"{base_url}/api/demand/selections"
    disabled = response_json(settings_page.request.get(f"{endpoint}/{bound['selection_id']}"))["body"]
    unaffected = response_json(settings_page.request.get(f"{endpoint}/{historical['selection_id']}"))["body"]
    assert disabled["auto_extract"] is False
    assert disabled["filters"] == bound["body"]["filters"] and disabled["filters"]["prompt_id"] == created_id
    assert unaffected == historical["body"], "Удаление затронуло настройки другого промпта"


def exercise(page, base_url, model_url, model_endpoint, artifacts):
    initial_requests = len(response_json(page.request.get(f"{model_url}/requests"))["requests"])
    historical, connection, names = seed_stand(page, base_url, model_endpoint)
    page.get_by_role("textbox", name="Название и ключевые навыки", exact=True).fill(VACANCY)
    page.get_by_role("spinbutton", name="Предел выборки", exact=True).fill("1")
    calculate = page.get_by_role("button", name="Рассчитать выборку", exact=True)
    with page.expect_response(f"{base_url}/api/demand/workspaces/sample") as sampled:
        calculate.click()
    workspace = response_json(sampled.value)
    workspace_url = f"{base_url}/api/demand/workspaces/{workspace['workspace_id']}"
    history_url = f"{workspace_url}/extractions"
    sample, checkbox = select_vacancy(page)
    created_id, settings_page, bound = create_and_edit_prompt(page, base_url, checkbox, names, artifacts)
    run_id = check_layout_and_start(page, sample, history_url, artifacts, names)
    delivered = ensure_delivered(page, model_url, initial_requests)
    published = response_json(page.request.get(f"{history_url}/{run_id}"))
    assert published["prompt_id"] == created_id and published["model"] == connection["model"]
    assert response_json(page.request.get(workspace_url))["body"]["input"] == workspace["body"]["input"]

    calculate.click()
    expect(sample.get_by_text(re.compile(r"^С извлечением 1 из 1\b"))).to_be_visible(timeout=30_000)
    show_published_result(page, created_id, names.edited_prompt)
    page.get_by_role("button", name="Зафиксировать спрос", exact=True).click()
    snapshot = page.get_by_role("link", name="Открыть сохранённый снимок", exact=True)
    expect(snapshot).to_be_visible()
    snapshot_url = urljoin(page.url, snapshot.get_attribute("href"))

    stale_page = page.context.new_page()
    stale_page.goto(page.url)
    stale_sample, stale_checkbox = select_vacancy(stale_page)
    stale_dialog = manual_dialog(stale_page, stale_sample)
    configure_dialog(stale_page, stale_dialog, names)
    delete_prompt(page, artifacts, names)
    check_after_deletion(settings_page, base_url, bound, historical, created_id)

    stale_dialog.get_by_role("button", name=START, exact=True).click()
    expect(stale_dialog.get_by_role("alert")).to_contain_text(re.compile(r"промпт", re.IGNORECASE))
    stale_dialog.get_by_role("button", name="Отмена", exact=True).click()
    expect(stale_checkbox).to_be_checked()
    fresh_dialog = manual_dialog(stale_page, stale_sample)
    fresh_dialog.get_by_role("combobox", name=PROMPT_FIELD).click()
    expect(stale_page.get_by_role("option", name=HISTORICAL_NAME, exact=True)).to_be_visible()
    expect(stale_page.get_by_role("option", name=names.edited_prompt, exact=True)).to_have_count(0)
    [remaining_run] = response_json(stale_page.request.get(history_url))["runs"]
    assert remaining_run["run_id"] == run_id and remaining_run["state"] == "succeeded"
    assert len(response_json(page.request.get(f"{model_url}/requests"))["requests"]) == initial_requests + 1
    settings_page.close()
    stale_page.close()

    open_workspace(page)
    with page.expect_response(f"{base_url}/api/demand/workspaces/sample") as refreshed:
        calculate.click()
    response_json(refreshed.value)
    expect(sample.get_by_text(re.compile(r"^С извлечением 1 из 1\b"))).to_be_visible(timeout=30_000)
    show_published_result(page, created_id, names.edited_prompt)
    page.goto(snapshot_url)
    expect(page.get_by_role("heading", name="Снимок спроса", exact=True)).to_be_visible()
    show_published_result(page, created_id, names.edited_prompt)
    return {
        "workspace_id": workspace["workspace_id"], "run_id": run_id, "prompt_id": created_id,
        "selection_id": bound["selection_id"], "snapshot_url": page.url, "delivered": delivered, "result": RESULT,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--url", required=True, help="Адрес отдельного приёмочного стенда")
    parser.add_argument("--model-url", help="Адрес тестовой модели для чтения /requests")
    parser.add_argument("--model-endpoint", help="Полный адрес /chat/completions, доступный исполнителю")
    parser.add_argument("--artifacts", type=Path, default=Path("/tmp/vacancy-extraction-prompts"))
    parser.add_argument("--baseline-check", action="store_true", help="Только проверить вкладку без записей в стенд")
    args = parser.parse_args()
    if not args.baseline_check and not args.model_url:
        parser.error("Для полной приёмки укажите --model-url")
    base_url = args.url.rstrip("/")
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch()
        try:
            context = browser.new_context(viewport=WIDE, locale="ru-RU")
            page = context.new_page()
            verify_prompts_tab(page, base_url)
            if args.baseline_check:
                return
            args.artifacts.mkdir(parents=True, exist_ok=True)
            model_url = args.model_url.rstrip("/")
            endpoint = args.model_endpoint or f"{model_url}/v1/chat/completions"
            result = exercise(page, base_url, model_url, endpoint, args.artifacts)
            result["browser"] = f"Chromium {browser.version}"
            result["viewports"] = {"wide": WIDE, "narrow": NARROW}
        finally:
            browser.close()
    (args.artifacts / "run.json").write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(f"Приёмка прошла. Кадры и отчёт сохранены в {args.artifacts}")


if __name__ == "__main__":
    main()
