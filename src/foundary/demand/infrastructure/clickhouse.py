"""Аналитический спрос продолжает читаться из существующего ClickHouse."""

from datetime import timezone
import os
import clickhouse_connect
from clickhouse_connect.driver.exceptions import ClickHouseError
from foundary.common import ApplicationError
from foundary.demand.domain.workspace import vacancy_record


def clickhouse_client():
    return clickhouse_connect.get_client(host=os.environ.get("FOUNDARY_CH_HOST", "127.0.0.1"), port=int(os.environ.get("FOUNDARY_CH_PORT", os.environ.get("CLICKHOUSE_HTTP_PORT", "11123"))), username=os.environ.get("CLICKHOUSE_USER", "foundary"), password=os.environ.get("CLICKHOUSE_PASSWORD", ""), settings={"readonly": 1}, connect_timeout=5, send_receive_timeout=30)


class ClickHouseVacancyReader:
    def list(self, limit):
        client = clickhouse_client()
        try:
            return list(client.query("SELECT id,vacancy_id,title,url,employer,description,key_skills FROM hh.vacancies FINAL ORDER BY id DESC LIMIT {limit:UInt32}", parameters={"limit": limit}).named_results())
        finally:
            client.close()

    def sample(self, filters, *, vacancy_id=None):
        conditions = []
        parameters = {"limit": 1 if vacancy_id else filters.limit}
        if vacancy_id:
            conditions.append("vacancy_id = {vacancy_id:String}")
            parameters["vacancy_id"] = vacancy_id
        if filters.search_query:
            conditions.append("search_query = {search_query:String}")
            parameters["search_query"] = filters.search_query
        if filters.experience:
            conditions.append("experience IN {experience:Array(String)}")
            parameters["experience"] = list(filters.experience)
        where = " AND ".join(conditions) or "1"
        prompt = ""
        if filters.prompt_id is not None:
            prompt = "AND prompt_id = {prompt:UInt32}"
            parameters["prompt"] = filters.prompt_id
        # Кортеж сохраняет NULL из выбранной редакции и связывает все поля с одним извлечением.
        query = f"""
            WITH sample AS (
                SELECT id, vacancy_id, title, url, employer, description, key_skills,
                       search_query, experience, updated_at, count() OVER () AS matched
                FROM hh.vacancies FINAL
                WHERE {where}
                ORDER BY id DESC LIMIT {{limit:UInt32}}
            ), extracts AS (
                SELECT vacancy_id, 1 AS found,
                    argMax(tuple(id, prompt_id, requirements, responsibilities, nice_to_have,
                                 human_verdict, updated_at), tuple(updated_at, prompt_id, id)) AS item
                FROM hh.vacancy_extractions FINAL
                WHERE vacancy_id IN (SELECT id FROM sample)
                  {prompt}
                GROUP BY vacancy_id
            )
            SELECT v.id AS id, v.vacancy_id AS vacancy_id, v.title AS title, v.url AS url,
                   v.employer AS employer, v.description AS description, v.key_skills AS key_skills,
                   v.search_query AS search_query, v.experience AS experience,
                   v.updated_at AS updated_at, v.matched AS matched,
                   e.found AS found, e.item.1 AS extraction_id, e.item.2 AS prompt_id,
                   e.item.3 AS requirements, e.item.4 AS responsibilities, e.item.5 AS nice_to_have,
                   e.item.6 AS human_verdict, e.item.7 AS extracted_at, p.model AS model,
                   p.name AS prompt_name
            FROM sample AS v
            LEFT JOIN extracts AS e ON e.vacancy_id = v.id
            LEFT ANY JOIN hh.prompts AS p ON p.id = e.item.2
            ORDER BY v.id DESC
        """
        try:
            client = clickhouse_client()
            try:
                rows = list(client.query(query, parameters=parameters).named_results())
            finally:
                client.close()
        except (ClickHouseError, OSError) as error:
            raise ApplicationError("DEMAND_SOURCE_UNAVAILABLE",
                                   "ClickHouse недоступен. Проверьте подключение и повторите загрузку.", 503) from error
        return [self._map(row) for row in rows], rows[0]["matched"] if rows else 0

    @staticmethod
    def _map(row):
        extraction = None
        if row["found"]:
            extraction = {"id": row["extraction_id"], "prompt_id": row["prompt_id"], "prompt_name": row["prompt_name"],
                          "model": row["model"], "updated_at": utc_iso(row["extracted_at"]),
                          "human_verdict": row["human_verdict"]}
        return vacancy_record(
            "clickhouse", str(row["id"]), row["vacancy_id"], row["title"], row["employer"], row["url"],
            {field: row[field] for field in ("key_skills", "requirements", "responsibilities", "nice_to_have", "description")},
            extraction=extraction, updated_at=utc_iso(row["updated_at"]), experience=row["experience"],
            search_query=row["search_query"],
        )


def utc_iso(value):
    return (value if value.tzinfo else value.replace(tzinfo=timezone.utc)).isoformat()
