"""Проверки поиска, версий, минимизации данных и состава выгрузки."""

import json
import shutil
import subprocess
from zipfile import ZipFile

import pytest
from pydantic import ValidationError

from foundary.common import ApplicationError
from foundary.demand.application.resume_export import make_archive
from foundary.demand.domain.resume_card import professional_data
from foundary.demand.infrastructure.resume_catalog import ResumeCatalog
from foundary.demand.infrastructure.resume_hh import ResumeSession, search_params
from foundary.demand.infrastructure.resume_queue import ResumeQueue
from foundary.runtime.resume_search import ResumeSearch


def test_search_strings_and_ranges():
    x = ResumeSearch(query="node.js разработчик", pos=["position", "workplace_position"], logic="phrase",
                     exp_period="last_three_years", extra="backend", exclude="Java",
                     filter_exp_industry="7", filter_exp_period="all_time", only_with_salary=True,
                     work_format=["REMOTE", "HYBRID"], salary_from=150000, currency_code="EUR")
    params = search_params(x.model_dump(mode="json"))
    assert params["pos"] == ["position,workplace_position", "full_text", "full_text"]
    assert params["logic"] == ["phrase", "normal", "except"]
    assert params["text"] == ["node.js разработчик", "backend", "Java"]
    assert params["exp_period"] == ["last_three_years", "all_time", "all_time"]
    assert params["filter_exp_period"] == "all_time"
    assert params["work_format"] == ["REMOTE", "HYBRID"]
    assert params["label"] == "only_with_salary"
    assert params["salary_from"] == 150000 and params["currency_code"] == "EUR"
    assert "currency_code" not in search_params({"currency_code": "RUB"})
    for bad in (dict(area="1&region=2"), dict(salary_from=10, salary_to=1), dict(pos=["full_text", "education"]),
                dict(work_format=["remote"]), dict(query="a\x00b"), dict(email="x")):
        with pytest.raises(ValidationError):
            ResumeSearch(**bad)


def test_pagination_dedup_and_current_access(monkeypatch):
    sess = ResumeSession(None, False)
    pages = []
    def fetch(path, projection, params):
        page = params.get("page", 0)
        pages.append(page)
        return dict(total=35000, available=3, next=1 if not page else None,
                    items=[dict(hash=key) for key in ("ab" if page == 0 else "bc")])
    monkeypatch.setattr(sess, "_read", fetch)
    assert sess.preview({}) == {"total": 35000, "available": 3}
    assert sess.search({}, lambda: False) == ["a", "b", "c"]
    assert pages == [0, 0, 1]
    sess.verified = True
    assert sess.search({}, lambda: False) == ["a", "b", "c"]
    assert sess.search({}, lambda: True) == []
    monkeypatch.setattr(sess, "_read", lambda *a: dict(total=4, available=3, next=5, items=[dict(hash="a")]))
    with pytest.raises(ApplicationError):
        sess.search({}, lambda: False)


def test_minimization_preserves_structure():
    data = professional_data({"title": "Разработчик", "name": "Имя", "contacts": ["x"],
                              "experience": [{"company": "Компания", "phone": "лишнее",
                                              "description": "Сократил время с 800 до 50 мс.\n\n"
                                                             "test@example.org +7 (901) 123-45-67 t.me/username @username"}]})
    assert data == {"title": "Разработчик", "experience": [{"company": "Компания", "description":
        "Сократил время с 800 до 50 мс.\n\n" + " ".join(["[контакт скрыт]"] * 4)}]}


@pytest.fixture
def catalog_records(db):
    catalog, queue = ResumeCatalog(db), ResumeQueue(db)
    def save(hh_id, title, *, complete=True, day=10):
        run_id = queue.enqueue(settings={"query": "тест"})["run_id"]
        with db.connection(write=True) as conn:
            change = catalog.save(conn, run_id, hh_id, {
                "complete": complete, "updated_at": f"2026-10-{day}T00:00:00+00:00",
                "resume": dict(title=title, region="Москва", total_experience="3 года 2 месяца",
                               skills=[{"name": "Node.js"}], work_format=["Удалённо"],
                               experience=[{"company": "Компания", "description": "Код\n\nОбзор"}])})
        return change
    return catalog, save


def test_catalog_versions_and_selection_membership(catalog_records):
    catalog, save = catalog_records
    assert save("aaa", "Первая") == "new"
    assert save("aaa", "Первая", day=12) == "unchanged"
    assert save("aaa", "Выдача", complete=False) == "unchanged"
    assert len(catalog.detail("aaa")["versions"]) == 1
    auto = catalog.save_selection(dict(kind="dynamic", name="Условия", filters={"query": "новая"}))
    assert not auto["count"]
    a = catalog.save_selection(dict(kind="manual", name="Список", ids=["aaa", "aaa"]))
    assert a["count"] == 1
    assert save("aaa", "Новая", day=13) == "updated"
    item = catalog.detail("aaa")
    assert [v["resume"]["title"] for v in item["versions"]] == ["Новая", "Первая"]
    assert len(item["selections"]) == 2
    assert catalog.search(dict(experience=["between3And6"], work_format=["Удалённо"], skills=["node.JS"]),
                          auto["selection_id"], "updated", 25, 0)["total"] == 1
    assert catalog.save_selection(dict(revision=1, remove=["aaa"]), a["selection_id"])["count"] == 0
    with pytest.raises(ApplicationError, match="изменена"):
        catalog.save_selection(dict(revision=1, add=["aaa"]), a["selection_id"])
    assert len(catalog.detail("aaa")["selections"]) == 1


def test_catalog_streamed_export(catalog_records):
    catalog, save = catalog_records
    save("abc", "Python")
    save("xyz", "Backend", complete=False)
    assert catalog.preview({}, None, None) == dict(total=2, complete=1, incomplete=1)
    assert catalog.preview({}, None, [])["total"] == 0
    for include in (False, True):
        rows = catalog.export_rows({}, None, None, include)
        with make_archive(rows, with_markdown=True, with_jsonl=True, include_source=include) as file, ZipFile(file) as z:
            lines = z.read("resumes.jsonl").splitlines()
            assert len(lines) == 1 + include
            item = json.loads(lines[0])
            assert ("url" in item["source"]) == include
            assert "Код\n\nОбзор" in z.read("markdown/00001.md").decode()


@pytest.mark.skipif(not shutil.which("node"), reason="Для проверки кода страницы нужен Node.js")
def test_hidden_or_truncated_experience_never_becomes_a_full_card():
    from foundary.demand.infrastructure.resume_hh import CARD_FIELDS, as_card

    script = """
        const resume = {
            title: {value:'Инженер'}, experience: {value:[{description:'Исходный текст'}]},
            skills: {value:'Подробности'}, contacts: {value:'Лишнее'}
        };
        let visible = true;
        const document = {
            querySelector: () => ({}),
            querySelectorAll: selector => selector.includes('resume-experience-value') ?
                (visible ? [{}] : []) : []
        };
        const project = """ + CARD_FIELDS + """;
        const full = project({resume});
        visible = false;
        const truncated = project({resume});
        visible = true;
        resume.hiddenFields = ['experience'];
        console.log(JSON.stringify([full, truncated, project({resume})]));
    """
    full, *partial = json.loads(subprocess.check_output(["node", "-e", script], text=True))
    assert full["complete"] and full["experience"][0]["description"] == "Исходный текст"
    assert "contacts" not in full
    for fields in partial:
        assert not fields["complete"] and fields["experience"] == []
        assert "about" not in as_card(fields)["resume"]


def test_contact_variants_and_missing_experience():
    from foundary.demand.infrastructure.resume_hh import as_card

    partial = as_card({"title": "Инженер", "complete": False, "experience": [{"description": "Скрыто"}],
                       "about": "Скрыто", "salary": {"amount": 200000, "currency": "RUB"}})
    assert partial["resume"]["experience"] == []
    assert "about" not in partial["resume"]
    safe = professional_data({"title": "Инженер", "about": "+7 (900) 000‑00‑00\nTelegram demo_name"})
    assert safe["about"] == "[контакт скрыт]\n[контакт скрыт]"


def test_daily_view_limit_is_distinct_from_unknown_layout(monkeypatch):
    from playwright.sync_api import sync_playwright

    with sync_playwright() as playwright:
        browser = playwright.chromium.launch()
        page = browser.new_page(java_script_enabled=False)
        session = ResumeSession(page, False)
        monkeypatch.setattr(session, "_open", lambda *args: None)
        for state, expected in (({"error": True, "viewLimit": "200"}, "HH_RESUME_DAILY_LIMIT"),
                                ({"error": True}, "HH_RESUME_INVALID")):
            page.set_content(
                '<template id="HH-Lux-InitialState">' + json.dumps({"resume": state}) + '</template>'
                '<div data-qa="resume-error-banner">Лимит просмотров</div>'
            )
            with pytest.raises(ApplicationError) as error:
                session.card("resume1")
            assert error.value.code == expected
        browser.close()


def test_unavailable_card_is_not_a_successful_summary(monkeypatch):
    sess = ResumeSession(None, True)
    def missing(*_):
        raise ApplicationError("HH_RESUME_UNAVAILABLE", "Резюме недоступно.", 404)
    monkeypatch.setattr(sess, "_read", missing)
    with pytest.raises(ApplicationError) as error:
        sess.card("resume1")
    assert error.value.code == "HH_RESUME_UNAVAILABLE"


def test_salary_currency_and_visibility(db):
    catalog, queue = ResumeCatalog(db), ResumeQueue(db)
    run_id = queue.enqueue(settings={"query": "тест"})["run_id"]
    with db.connection(write=True) as conn:
        for i, unit in enumerate(("RUR", "USD")):
            catalog.save(conn, run_id, str(i), dict(complete=True, resume={
                "title": "Тест", "salary": {"amount": 3000, "currency": unit},
            }))
        catalog.unavailable(conn, run_id, "0")
    assert catalog.detail("0")["available"] is False
    assert catalog.search({"salary_from": 2000}, None, "salary", 25, 0)["total"] == 1
    assert catalog.search({}, None, "salary", 25, 0)["total"] == 2
