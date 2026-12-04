"""Подготовка и сохранение спроса из готовых данных одной вакансии или ниши."""

from dataclasses import asdict, replace
from datetime import datetime, timezone
from typing import Protocol

from foundary.common import ApplicationError, checksum, new_id
from foundary.demand.application.frequency_export import frequency_archive
from foundary.demand.domain.frequency import TEXT_SOURCES
from foundary.demand.domain.workspace import MAX_SAMPLE, DemandInput, FrequencyOptions, VacancyFilters, calculate, vacancy_record


class SampleReader(Protocol):
    def sample(self, filters: VacancyFilters, *, vacancy_id: str | None = None) -> tuple[list[dict], int]: ...
    def latest_extractions(self, card_ids: set[int], prompt_id: int | None) -> dict[int, dict]: ...
    def catalog(self) -> dict: ...
    def prompt(self, prompt_id: int) -> dict | None: ...


class UrlVacancyReader(Protocol):
    def resolve(self, url: str) -> dict: ...


class DemandStore(Protocol):
    def read(self, workspace_id: str) -> dict: ...
    def write(self, workspace_id: str, expected_revision: int, body: dict, *, selection_revision: int | None = None) -> dict: ...
    def freeze(self, workspace_id: str, revision: int, snapshot_id: str, body: dict, digest: str) -> dict: ...
    def snapshot(self, snapshot_id: str) -> dict: ...
    def snapshots(self, workspace_id: str) -> list[dict]: ...
    def selections(self) -> list[dict]: ...
    def selection(self, selection_id: str) -> dict: ...
    def save_selection(self, selection_id: str, name: str, revision: int, body: dict) -> dict: ...


class DemandWorkspaces:
    def __init__(self, vacancies: SampleReader, urls: UrlVacancyReader, store: DemandStore, prompts):
        self.vacancies = vacancies
        self.urls = urls
        self.store = store
        self.prompts = prompts

    def read(self, workspace_id):
        return self.store.read(workspace_id)

    def catalog(self):
        catalog = self.vacancies.catalog()
        return {**catalog, "prompts": self.prompts.active_summaries(catalog["prompts"]), "max_sample": MAX_SAMPLE}

    def prompt(self, prompt_id):
        return self.prompts.prompt(prompt_id)

    def prompt_detail(self, prompt_id):
        return self.prompts.prompt(prompt_id, with_usage=True)

    def active_prompt(self, prompt_id, revision=None):
        return self.prompts.active(prompt_id, revision)

    def save_prompt(self, name, prompt_text, prompt_id=None, revision=None):
        name = name.strip()
        if not name or not prompt_text.strip() or "\x00" in name or "\x00" in prompt_text:
            raise ApplicationError("DEMAND_PROMPT_INVALID", "Введите название и текст промпта без нулевых символов.")
        if prompt_id is None:
            return self.prompts.create(name, prompt_text)
        return self.prompts.update(prompt_id, revision, name, prompt_text)

    def delete_prompt(self, prompt_id, revision):
        self.prompts.delete(prompt_id, revision)

    def selections(self):
        return self.store.selections()

    def selection(self, selection_id):
        return self.store.selection(selection_id)

    def save_selection(self, name, value: DemandInput, selection_id=None, revision=0, *, auto_extract=False):
        name = name.strip()
        if not name or len(name) > 100 or "\x00" in name:
            raise ApplicationError("DEMAND_SELECTION_NAME_INVALID", "Введите имя настройки отбора до 100 символов.")
        if auto_extract and value.filters.prompt_id is None:
            raise ApplicationError("COLLECTION_PROMPT_REQUIRED", "Выберите промпт для авторазбора.")
        return self.store.save_selection(selection_id or new_id(), name, revision, {**asdict(value), "auto_extract": auto_extract})

    def sample_selection(self, selection_id, selection_revision, workspace_revision):
        selection = self.selection(selection_id)
        if selection["revision"] != selection_revision:
            raise ApplicationError("DEMAND_SELECTION_CONFLICT",
                                   "Настройки отбора уже изменились. Откройте актуальную редакцию.", 409)
        settings = selection["body"]
        value = DemandInput(VacancyFilters(**settings["filters"]), FrequencyOptions(**settings["frequency"]))
        return self.sample(value, selection_id, workspace_revision, selection=selection)

    def sample(self, value: DemandInput, workspace_id=None, revision=0, *, selection=None):
        old = self._revision(workspace_id, revision)["body"] if revision else {}
        if workspace_id and not selection and old.get("selection"):
            raise ApplicationError("DEMAND_SELECTION_REQUIRED", "Пересчитайте выборку из сохранённых настроек.", 409)
        if value.source == "niche":
            rows, matched = self.vacancies.sample(value.filters)
            if value.filters.limit is None and matched > MAX_SAMPLE:
                raise ApplicationError("DEMAND_SAMPLE_TOO_LARGE",
                                       f"Найдено {matched} вакансий. Предел расчёта {MAX_SAMPLE}. "
                                       "Уточните фильтры или укажите ограниченный размер выборки.")
        else:
            rows, matched = [self._point(value)], 1
            value = replace(value, frequency=replace(value.frequency, min_df=1))
            if value.source in {"url", "text"}:
                sources = ("key_skills", "description") if value.source == "url" else ("description",)
                value = replace(value, value=rows[0]["url"] or value.value,
                                frequency=replace(value.frequency, sources=sources))

        self.prompts.describe_extractions(rows)

        current_keys = {row["key"] for row in rows}
        excluded = sorted(current_keys.intersection(old.get("excluded_vacancies", []))) if value.source == "niche" else []
        deselected = old.get("deselected_terms", [])
        data = {
            "format_version": "1.0",
            "mode": "niche" if value.source == "niche" else "point",
            "input": asdict(value),
            "normalization": {"algorithm": "foundary-frequency-v1", "lemmatizer": "pymorphy3==2.0.6",
                              "dictionary": "pymorphy3-dicts-ru==2.4.417150.4580142"},
            "vacancies": rows, "matched_count": matched, "excluded_vacancies": excluded,
            "deselected_terms": deselected,
            **calculate(rows, set(excluded), set(deselected), value.frequency, point=value.source != "niche"),
        }
        if selection:
            data["selection"] = {"id": workspace_id, "name": selection["name"], "revision": selection["revision"]}
            return self.store.write(workspace_id, revision, data, selection_revision=selection["revision"])
        return self.store.write(workspace_id or new_id(), revision, data)

    def _point(self, value):
        if value.source == "id":
            rows, _ = self.vacancies.sample(value.filters, vacancy_id=value.value)
            if not rows:
                raise ApplicationError("VACANCY_NOT_FOUND", "Вакансия с таким hh-id отсутствует в ClickHouse.", 404)
            return rows[0]
        if value.source == "url":
            return self.urls.resolve(value.value)
        return vacancy_record("text", "text", None, None, None, None, {"description": value.value})

    def exclude(self, workspace_id, revision, key, included):
        return self.set_vacancy_participation(workspace_id, revision, (key,), included)

    def set_vacancy_participation(self, workspace_id, revision, keys, included):
        data = self._revision(workspace_id, revision)["body"]
        vacancy_keys = set(keys)
        if data["mode"] != "niche" or not vacancy_keys <= {row["key"] for row in data["vacancies"]}:
            raise ApplicationError("VACANCY_NOT_FOUND", "Вакансия отсутствует в нишевой выборке.", 404)
        excluded = set(data["excluded_vacancies"])
        if included:
            excluded.difference_update(vacancy_keys)
        else:
            excluded.update(vacancy_keys)
        options = FrequencyOptions(**data["input"]["frequency"])
        data.update(excluded_vacancies=sorted(excluded),
                    **calculate(data["vacancies"], excluded, set(data["deselected_terms"]), options))
        return self.store.write(workspace_id, revision, data)

    def preview_frequency_export(self, workspace_id, revision, keys, sections, prompt_id):
        _, rows, extractions = self._frequency_export_input(workspace_id, revision, keys, sections, prompt_id)
        return {"covered": len(extractions), "total": len(rows)}

    def export_frequency(self, workspace_id, revision, keys, sections, prompt_id):
        options, rows, extractions = self._frequency_export_input(workspace_id, revision, keys, sections, prompt_id)
        prefix = f"{datetime.now(timezone.utc):%Y%m%dT%H%M%SZ}_vacancy-frequency"
        archive = frequency_archive(prefix, sections, rows, extractions, options)
        return f"{prefix}.zip", archive

    def _frequency_export_input(self, workspace_id, revision, keys, sections, prompt_id):
        data = self._revision(workspace_id, revision)["body"]
        selected = set(keys)
        rows = [row for row in data["vacancies"] if row["key"] in selected]
        if len(rows) != len(selected):
            raise ApplicationError("VACANCY_NOT_FOUND", "Вакансия отсутствует в рабочей выборке.", 404)
        options = FrequencyOptions(**data["input"]["frequency"])
        extractions = {}
        if set(sections).intersection(TEXT_SOURCES):
            card_ids = {int(row["key"]) for row in rows if row["source"] == "clickhouse"}
            extractions = self.vacancies.latest_extractions(card_ids, prompt_id)
        return options, rows, extractions

    def select(self, workspace_id, revision, term, selected):
        data = self._revision(workspace_id, revision)["body"]
        item = next((item for item in data["terms"] if item["term"] == term), None)
        if item is None:
            raise ApplicationError("DEMAND_TERM_NOT_FOUND", "Термин отсутствует в расчёте.", 404)
        deselected = set(data["deselected_terms"])
        (deselected.discard if selected else deselected.add)(term)
        item["selected"] = selected
        data["deselected_terms"] = sorted(deselected)
        return self.store.write(workspace_id, revision, data)

    def freeze(self, workspace_id, revision):
        body = self._revision(workspace_id, revision)["body"]
        if not body["included_count"] or not any(field["filled"] for field in body["field_counts"].values()):
            raise ApplicationError("DEMAND_EMPTY", "Включите вакансии с заполненными полями для расчёта.")
        excluded = set(body["excluded_vacancies"])
        body["vacancies"] = [row for row in body["vacancies"] if row["key"] not in excluded]
        body["selected_terms"] = [item["term"] for item in body["terms"] if item["selected"]]
        return self.store.freeze(workspace_id, revision, new_id(), body, checksum(body))

    def snapshot(self, snapshot_id):
        return self.store.snapshot(snapshot_id)

    def snapshots(self, workspace_id):
        return self.store.snapshots(workspace_id)

    def _revision(self, workspace_id, revision):
        workspace = self.read(workspace_id)
        if workspace["revision"] != revision:
            raise ApplicationError("DEMAND_REVISION_CONFLICT",
                                   "Выборка уже изменилась. Откройте её текущую редакцию и повторите действие.", 409)
        return workspace
