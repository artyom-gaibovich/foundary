"""Прикладной контракт чтения готовых вакансий."""

from dataclasses import dataclass
from typing import Protocol


class VacancyReadRepository(Protocol):
    def list(self, limit: int) -> list[dict]: ...


@dataclass(frozen=True)
class VacancyInput:
    limit: int = 30


@dataclass(frozen=True)
class VacancyOutput:
    vacancies: tuple[dict, ...]


class ReadVacanciesUseCase:
    def __init__(self, vacancies: VacancyReadRepository):
        self.vacancies = vacancies

    def execute(self, value: VacancyInput) -> VacancyOutput:
        return VacancyOutput(tuple(self.vacancies.list(min(max(value.limit, 1), 100))))
