"""Чтение сырого текста вакансий из домена hh для частотного анализа спроса ниши.

Повторяет выборки DAG word_frequency (career-system) на стороне foundary: тексты LLM-разбора
(hh.vacancy_extractions) и теги key_skills (hh.vacancies) под фильтром search_query/experience.
Лемматизация и подсчёт частот — в ядре tools/adapt/frequency.py; здесь только SQL и параметры
(слой доступа к данным). БД общая, поэтому комплект частотки собирается прямым запросом, а не
читается из внешних CSV Prospector.

Связь таблиц: hh.vacancy_extractions.vacancy_id ссылается на hh.vacancies.id (внутренний
суррогат), поэтому тексты разбора берутся по этому id через INNER JOIN.
"""

from __future__ import annotations

# Чистые текстовые колонки LLM-разбора → имя колонки в hh.vacancy_extractions.
TEXT_COLUMNS = {
    "requirements": "requirements",
    "responsibilities": "responsibilities",
    "nice_to_have": "nice_to_have",
}

# Коды опыта работы hh (значения hh.vacancies.experience).
EXPERIENCE_VALUES = ("noExperience", "between1And3", "between3And6", "moreThan6")


def _filter_clause(search_query, experience):
    """WHERE по фильтрам ниши и dict именованных параметров ClickHouse.

    experience — список кодов опыта; пустой/None означает «все» (без фильтра).
    """
    where, params = [], {}
    if search_query:
        where.append("v.search_query = {sq:String}")
        params["sq"] = search_query
    if experience:
        where.append("v.experience IN {exp:Array(String)}")
        params["exp"] = list(experience)
    clause = (" WHERE " + " AND ".join(where)) if where else ""
    return clause, params


def fetch_text_rows(client, source, *, search_query=None, experience=None, extract_prompt_id=None):
    """[(текст,)] из чистой колонки hh.vacancy_extractions для source под фильтром ниши.

    Последний разбор на вакансию (argMax по updated_at); при extract_prompt_id — именно разбор
    этого промпта. source берётся из TEXT_COLUMNS (безопасно для подстановки имени колонки).
    """
    if source not in TEXT_COLUMNS:
        raise ValueError(f"неизвестный текстовый источник: {source!r}")
    col = TEXT_COLUMNS[source]
    clause, params = _filter_clause(search_query, experience)
    sub_where = ""
    if extract_prompt_id:
        sub_where = " WHERE prompt_id = {epid:UInt32}"
        params["epid"] = int(extract_prompt_id)
    sql = (
        f"SELECT e.{col} FROM hh.vacancies AS v FINAL "
        f"INNER JOIN ("
        f"  SELECT vacancy_id, argMax({col}, updated_at) AS {col} "
        f"  FROM hh.vacancy_extractions FINAL{sub_where} GROUP BY vacancy_id"
        f") e ON e.vacancy_id = v.id"
        f"{clause} ORDER BY v.id"
    )
    return client.query(sql, parameters=params).result_rows


def fetch_skills_rows(client, *, search_query=None, experience=None):
    """[(key_skills,)] из hh.vacancies под фильтром ниши (теги не зависят от LLM-разбора)."""
    clause, params = _filter_clause(search_query, experience)
    sql = f"SELECT v.key_skills FROM hh.vacancies AS v FINAL{clause}"
    return client.query(sql, parameters=params).result_rows
