"""Подготовка и сохранение спроса из готовых данных одной вакансии или ниши."""

from dataclasses import asdict, replace
from typing import Protocol

from foundary.common import ApplicationError, checksum, new_id
from foundary.demand.domain.workspace import DemandInput, FrequencyOptions, VacancyFilters, calculate, vacancy_record


class SampleReader(Protocol):
    def sample(self, filters: VacancyFilters, *, vacancy_id: str | None = None) -> tuple[list[dict], int]: ...


class UrlVacancyReader(Protocol):
    def resolve(self, url: str) -> dict: ...


class DemandStore(Protocol):
    def read(self, workspace_id: str) -> dict: ...
    def write(self, workspace_id: str, expected_revision: int, body: dict) -> dict: ...
    def freeze(self, workspace_id: str, revision: int, snapshot_id: str, body: dict, digest: str) -> dict: ...
    def snapshot(self, snapshot_id: str) -> dict: ...


class DemandWorkspaces:
    def __init__(self, vacancies: SampleReader, urls: UrlVacancyReader, store: DemandStore):
        self.vacancies = vacancies
        self.urls = urls
        self.store = store

    def read(self, workspace_id):
        return self.store.read(workspace_id)

    def sample(self, value: DemandInput, workspace_id=None, revision=0):
        old = self._revision(workspace_id, revision)["body"] if workspace_id else {}
        if value.source == "niche":
            rows, matched = self.vacancies.sample(value.filters)
        else:
            rows, matched = [self._point(value)], 1
            value = replace(value, frequency=replace(value.frequency, min_df=1))
            if value.source in {"url", "text"}:
                sources = ("key_skills", "description") if value.source == "url" else ("description",)
                value = replace(value, value=rows[0]["url"] or value.value,
                                frequency=replace(value.frequency, sources=sources))

        excluded = old.get("excluded_vacancies", []) if value.source == "niche" else []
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
        data = self._revision(workspace_id, revision)["body"]
        if data["mode"] != "niche" or key not in {row["key"] for row in data["vacancies"]}:
            raise ApplicationError("VACANCY_NOT_FOUND", "Вакансия отсутствует в нишевой выборке.", 404)
        excluded = set(data["excluded_vacancies"])
        (excluded.discard if included else excluded.add)(key)
        options = FrequencyOptions(**data["input"]["frequency"])
        data.update(excluded_vacancies=sorted(excluded),
                    **calculate(data["vacancies"], excluded, set(data["deselected_terms"]), options))
        return self.store.write(workspace_id, revision, data)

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

    def _revision(self, workspace_id, revision):
        workspace = self.read(workspace_id)
        if workspace["revision"] != revision:
            raise ApplicationError("DEMAND_REVISION_CONFLICT",
                                   "Выборка уже изменилась. Откройте её текущую редакцию и повторите действие.", 409)
        return workspace
