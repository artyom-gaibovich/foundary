"""Прикладной контракт чтения готовых вакансий."""

from dataclasses import dataclass
from typing import Protocol
from foundary.common import view_json


class VacancyReadRepository(Protocol):
    def list(self, limit: int) -> list[dict]: ...


@dataclass(frozen=True)
class VacancyInput:
    limit: int = 30


@dataclass(frozen=True)
class VacancyOutput:
    vacancies_json: str


class ReadVacanciesUseCase:
    def __init__(self, vacancies: VacancyReadRepository):
        self.vacancies = vacancies

    def execute(self, value: VacancyInput) -> VacancyOutput:
        return VacancyOutput(view_json(self.vacancies.list(min(max(value.limit, 1), 100))))
