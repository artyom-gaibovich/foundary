"""Чтение спроса вакансии из домена hh (для точечной адаптации, разбора отказа, письма).

Собирает требования вакансии из hh.vacancies (теги key_skills + метаданные) и hh.vacancy_extractions
(LLM-разбор на requirements/responsibilities/nice_to_have). Форма результата повторяет строку
CSV-экспорта Prospector, которую ждут детерминированные ядра (plan_point и др.).

Связь таблиц: hh.vacancy_extractions.vacancy_id ссылается на hh.vacancies.id (внутренний суррогат),
а не на строковый hh-id — поэтому extractions читаются по внутреннему id найденной вакансии.
"""

from __future__ import annotations


def read_vacancy_demand(client, vacancy_id):
    """hh.* → dict спроса одной вакансии по строковому hh-id (hh.vacancies.vacancy_id).

    Бросает LookupError, если вакансия не найдена. Разбор (extractions) может отсутствовать —
    тогда requirements/responsibilities/nice_to_have пустые (point отработает по key_skills).
    """
    head = list(client.query(
        "SELECT id, vacancy_id, title, employer, url, experience, key_skills "
        "FROM hh.vacancies FINAL WHERE vacancy_id = {v:String} LIMIT 1",
        parameters={"v": str(vacancy_id)},
    ).named_results())
    if not head:
        raise LookupError(f"вакансия hh с vacancy_id={vacancy_id!r} не найдена в hh.vacancies")
    v = head[0]

    ext = list(client.query(
        "SELECT requirements, responsibilities, nice_to_have "
        "FROM hh.vacancy_extractions FINAL WHERE vacancy_id = {id:UInt32} "
        "ORDER BY updated_at DESC LIMIT 1",
        parameters={"id": v["id"]},
    ).named_results())
    e = ext[0] if ext else {}

    return {
        "vacancy_id": v["vacancy_id"],
        "title": v["title"],
        "employer": v["employer"],
        "url": v["url"],
        "experience": v["experience"],
        "key_skills": v["key_skills"] or "",
        "requirements": e.get("requirements") or "",
        "responsibilities": e.get("responsibilities") or "",
        "nice_to_have": e.get("nice_to_have") or "",
    }
