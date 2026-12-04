"""Аналитический спрос продолжает читаться из существующего ClickHouse."""

from contextlib import contextmanager
from datetime import timezone
import os

import clickhouse_connect
from clickhouse_connect.driver.exceptions import ClickHouseError
from foundary.common import ApplicationError
from foundary.demand.domain.collection import search_words
from foundary.demand.domain.workspace import MAX_SAMPLE, vacancy_record

SEARCH_TOKENS = r"[\p{L}\p{N}_+#]+(?:\.[\p{L}\p{N}_+#]+)*"


def clickhouse_client(*, writable=False):
    return clickhouse_connect.get_client(host=os.environ.get("FOUNDARY_CH_HOST", "127.0.0.1"), port=int(os.environ.get("FOUNDARY_CH_PORT", os.environ.get("CLICKHOUSE_HTTP_PORT", "11123"))), username=os.environ.get("CLICKHOUSE_USER", "foundary"), password=os.environ.get("CLICKHOUSE_PASSWORD", ""), settings={} if writable else {"readonly": 1}, connect_timeout=5, send_receive_timeout=30)


@contextmanager
def demand_client():
    try:
        client = clickhouse_client()
        try:
            yield client
        finally:
            client.close()
    except (ClickHouseError, OSError) as error:
        raise ApplicationError("DEMAND_SOURCE_UNAVAILABLE",
                               "ClickHouse недоступен. Проверьте подключение и повторите загрузку.", 503) from error


def sample_conditions(filters, vacancy_id, has_publication, card_ids=None):
    if vacancy_id:
        return "vacancy_id = {vacancy_id:String}", {"limit": 1, "vacancy_id": vacancy_id}
    conditions = []
    parameters = {"limit": MAX_SAMPLE if filters.limit is None else filters.limit}
    if filters.search_query:
        parameters["words"] = sorted(search_words(filters.search_query))
        parameters["token_pattern"] = SEARCH_TOKENS
        conditions.append("""notEmpty({words:Array(String)}) AND hasAll(
            arrayMap(token -> multiIf(token = 'golang', 'go', token = 'node.js', 'nodejs', token),
                     extractAll(lowerUTF8(concat(ifNull(title, ''), ' ', ifNull(key_skills, ''))),
                                {token_pattern:String})),
            {words:Array(String)})""")
    if card_ids is not None:
        parameters["card_ids"] = list(card_ids)
        conditions.append("id IN {card_ids:Array(UInt32)}" if card_ids else "0")
    if filters.collection_query:
        conditions.append("search_query = {collection_query:String}")
        parameters["collection_query"] = filters.collection_query
    if filters.experience:
        conditions.append("experience IN {experience:Array(String)}")
        parameters["experience"] = list(filters.experience)
    if not has_publication:
        if filters.unknown_publication == "exclude":
            conditions.append("0")
    elif filters.unknown_publication == "only":
        conditions.append("published_at IS NULL")
    elif filters.publication_days is not None:
        parameters["days"] = filters.publication_days
        recent = "published_at BETWEEN subtractDays(now64(6, 'UTC'), {days:UInt16}) AND now64(6, 'UTC')"
        conditions.append(f"({recent} OR published_at IS NULL)" if filters.unknown_publication == "include" else recent)
    elif filters.unknown_publication == "exclude":
        conditions.append("published_at IS NOT NULL")
    return " AND ".join(conditions) or "1", parameters


def latest_extractions_query(vacancy_condition, prompt_id, parameters):
    prompt_condition = ""
    if prompt_id is not None:
        prompt_condition = "AND prompt_id = {prompt:UInt32}"
        parameters["prompt"] = prompt_id
    # Кортеж сохраняет NULL и связывает все поля с одной редакцией извлечения.
    return f"""
        SELECT vacancy_id, 1 AS found,
            argMax(tuple(id, prompt_id, requirements, responsibilities, nice_to_have,
                         human_verdict, updated_at), tuple(updated_at, prompt_id, id)) AS item
        FROM hh.vacancy_extractions FINAL
        WHERE {vacancy_condition} {prompt_condition}
        GROUP BY vacancy_id
    """


class ClickHouseVacancyReader:
    def __init__(self, collection_cards=None):
        self.collection_cards = collection_cards

    def list(self, limit):
        client = clickhouse_client()
        try:
            return list(client.query("SELECT id,vacancy_id,title,url,employer,description,key_skills FROM hh.vacancies FINAL ORDER BY id DESC LIMIT {limit:UInt32}", parameters={"limit": limit}).named_results())
        finally:
            client.close()

    def sample(self, filters, *, vacancy_id=None):
        card_ids = None
        if filters.collection_run_id and not vacancy_id:
            if self.collection_cards is None:
                raise ApplicationError("COLLECTION_SAMPLE_UNAVAILABLE", "История сбора недоступна.", 503)
            card_ids = self.collection_cards(filters.collection_run_id)
        with demand_client() as client:
            columns = {name for (name,) in client.query("""
                SELECT name FROM system.columns WHERE database = 'hh' AND table = 'vacancies'
                AND name IN ('published_at', 'archived')
                """).result_rows}
            rows = self._sample(client, filters, vacancy_id, columns, card_ids)
        return [self._map(row) for row in rows], rows[0]["matched"] if rows else 0

    @staticmethod
    def _sample(client, filters, vacancy_id, columns, card_ids=None):
        where, parameters = sample_conditions(filters, vacancy_id, "published_at" in columns, card_ids)
        publication = "published_at" if "published_at" in columns else "NULL AS published_at"
        archive = "archived" if "archived" in columns else "NULL AS archived"
        extracts = latest_extractions_query("vacancy_id IN (SELECT id FROM sample)", filters.prompt_id, parameters)
        query = f"""
            WITH sample AS (
                SELECT id, vacancy_id, title, url, employer, description, key_skills,
                       search_query, experience, updated_at, {publication}, {archive}, count() OVER () AS matched
                FROM hh.vacancies FINAL
                WHERE {where}
                ORDER BY published_at DESC NULLS LAST, id DESC LIMIT {{limit:UInt32}}
            ), extracts AS ({extracts})
            SELECT v.id AS id, v.vacancy_id AS vacancy_id, v.title AS title, v.url AS url,
                   v.employer AS employer, v.description AS description, v.key_skills AS key_skills,
                   v.search_query AS search_query, v.experience AS experience,
                   v.updated_at AS updated_at, v.published_at AS published_at, v.archived AS archived, v.matched AS matched,
                   e.found AS found, e.item.1 AS extraction_id, e.item.2 AS prompt_id,
                   e.item.3 AS requirements, e.item.4 AS responsibilities, e.item.5 AS nice_to_have,
                   e.item.6 AS human_verdict, e.item.7 AS extracted_at, p.model AS model,
                   p.name AS prompt_name
            FROM sample AS v
            LEFT JOIN extracts AS e ON e.vacancy_id = v.id
            LEFT ANY JOIN (
                SELECT id, name, model FROM hh.prompts WHERE type = 'extract'
                ORDER BY id, created_at DESC LIMIT 1 BY id
            ) AS p ON p.id = e.item.2
            ORDER BY v.published_at DESC NULLS LAST, v.id DESC
        """
        return list(client.query(query, parameters=parameters).named_results())

    def latest_extractions(self, card_ids, prompt_id):
        if not card_ids:
            return {}
        parameters = {"card_ids": sorted(card_ids)}
        extracts = latest_extractions_query("vacancy_id IN {card_ids:Array(UInt32)}", prompt_id, parameters)
        with demand_client() as client:
            rows = client.query(f"""
                SELECT vacancy_id, item.3 AS requirements, item.4 AS responsibilities, item.5 AS nice_to_have
                FROM ({extracts})
                """, parameters=parameters).named_results()
            return {row["vacancy_id"]: row for row in rows}

    def catalog(self):
        with demand_client() as client:
            queries = client.query("""
                SELECT DISTINCT search_query FROM hh.vacancies FINAL
                WHERE notEmpty(ifNull(search_query, '')) ORDER BY search_query
            """).result_rows
            prompts = list(client.query("""
                SELECT id, name, model FROM hh.prompts WHERE type = 'extract'
                ORDER BY id, created_at DESC LIMIT 1 BY id
            """).named_results())
        return {"collection_queries": [query for (query,) in queries], "prompts": prompts}

    def extraction_cards(self, card_ids):
        with demand_client() as client:
            rows = client.query("""
                SELECT id, vacancy_id, title, description, key_skills, updated_at
                FROM hh.vacancies FINAL WHERE id IN {card_ids:Array(UInt32)}
                """, parameters={"card_ids": sorted(card_ids)}).named_results()
            cards = {}
            for row in rows:
                card_id = row.pop("id")
                row["updated_at"] = utc_iso(row["updated_at"])
                cards[card_id] = row
            return cards

    def prompt(self, prompt_id):
        with demand_client() as client:
            row = next(client.query("""
                SELECT id, name, model, prompt_text, created_at FROM hh.prompts WHERE type = 'extract' AND id = {id:UInt32}
                ORDER BY created_at DESC LIMIT 1
            """, parameters={"id": prompt_id}).named_results(), None)
            return {**row, "created_at": utc_iso(row["created_at"])} if row is not None else None

    def prompt_id_exists(self, prompt_id):
        with demand_client() as client:
            return bool(client.query("SELECT 1 FROM hh.prompts WHERE id = {id:UInt32} LIMIT 1",
                                     parameters={"id": prompt_id}).result_rows)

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
            search_query=row["search_query"], published_at=utc_iso(row["published_at"]) if row["published_at"] else None,
            archived=None if row["archived"] is None else bool(row["archived"]),
        )


def utc_iso(value):
    return (value if value.tzinfo else value.replace(tzinfo=timezone.utc)).isoformat()
