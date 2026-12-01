"""Запись в существующий каталог ClickHouse с прежними аналитическими ключами."""

from contextlib import contextmanager
from datetime import datetime, timedelta, timezone

from clickhouse_connect.driver.exceptions import ClickHouseError

from foundary.common import ApplicationError, canonical
from foundary.demand.domain.collection import CARD_FIELDS
from foundary.demand.infrastructure.clickhouse import clickhouse_client, utc_iso

CARD_TIMES = ("published_at", "loaded_at", "created_at", "updated_at")


class ClickHouseCollectionCatalog:
    @contextmanager
    def connection(self):
        try:
            client = clickhouse_client(writable=True)
            try:
                yield CollectionCatalogSession(client)
            finally:
                client.close()
        except (ClickHouseError, OSError) as error:
            raise ApplicationError("COLLECTION_CATALOG_UNAVAILABLE", "Не удалось записать данные в ClickHouse. Повторите запуск.", 503) from error


class CollectionCatalogSession:
    def __init__(self, client):
        self.client = client

    def prepare(self):
        self.client.command("""
            ALTER TABLE hh.vacancies
            ADD COLUMN IF NOT EXISTS published_at Nullable(DateTime64(6, 'UTC')),
            ADD COLUMN IF NOT EXISTS archived Nullable(Bool),
            ADD COLUMN IF NOT EXISTS loaded_at Nullable(DateTime64(6, 'UTC'))
            """)
    def prepare_extractions(self):
        self.client.command("""
            ALTER TABLE hh.vacancy_extractions
            ADD COLUMN IF NOT EXISTS collection_digest Nullable(String),
            ADD COLUMN IF NOT EXISTS publication_order UInt64 DEFAULT 0,
            ADD COLUMN IF NOT EXISTS vacancy_updated_at Nullable(DateTime64(6, 'UTC'))
            """)

    def current(self, hh_id):
        row = next(self.client.query("""
            SELECT id, title, url, employer, description, key_skills, salary, experience, area,
                   published_at, archived, search_query, created_at
            FROM hh.vacancies FINAL WHERE vacancy_id = {hh_id:String}
            ORDER BY id LIMIT 1
            """, parameters={"hh_id": hh_id}).named_results(), None)
        if row:
            row["created_at"] = utc_iso(row["created_at"])
            row["published_at"] = utc_iso(row["published_at"]) if row["published_at"] else None
        return row

    def maximum_key(self):
        return self.client.query("SELECT max(id) FROM hh.vacancies").first_row[0]

    def save_card(self, card_id, hh_id, card):
        columns = ("id", "vacancy_id", *CARD_FIELDS, "search_query", "loaded_at", "created_at", "updated_at")
        values = {"id": card_id, "vacancy_id": hh_id, **card}
        for field in CARD_TIMES:
            values[field] = datetime.fromisoformat(values[field]) if values[field] else None
        self.client.insert("hh.vacancies", [[values[name] for name in columns]], column_names=columns)

    def save_extraction(self, card_id, prompt_id, result, version, digest, publication_order):
        try:
            return self._save_extraction(card_id, prompt_id, result, version, digest, publication_order)
        except (ClickHouseError, OSError):
            raise ApplicationError("COLLECTION_EXTRACTION_WRITE_FAILED", "Не удалось записать извлечение в ClickHouse.", 503) from None

    def _save_extraction(self, card_id, prompt_id, result, version, digest, publication_order):
        previous = next(self.client.query("""
            SELECT id, publication_order, created_at, updated_at, vacancy_updated_at, collection_digest,
                   human_verdict, human_note
            FROM hh.vacancy_extractions FINAL
            WHERE vacancy_id = {card:UInt32} AND prompt_id = {prompt:UInt32}
            """, parameters={"card": card_id, "prompt": prompt_id}).named_results(), None)
        if previous:
            previous_version = previous["vacancy_updated_at"]
            if previous["publication_order"] == publication_order:
                return True
            if previous["publication_order"] > publication_order or (
                previous_version and datetime.fromisoformat(utc_iso(previous_version)) > version
            ):
                return False
        now = datetime.now(timezone.utc)
        # ReplacingMergeTree выбирает запись по updated_at, даже если часы исполнителя отстают.
        updated_at = now
        if previous:
            previous_time = datetime.fromisoformat(utc_iso(previous["updated_at"]))
            updated_at = max(now, previous_time + timedelta(microseconds=1))
        columns = ("id", "vacancy_id", "prompt_id", "requirements", "responsibilities", "nice_to_have",
                   "raw", "created_at", "updated_at", "collection_digest", "publication_order", "vacancy_updated_at",
                   "human_verdict", "human_note")
        fields = [result[name] for name in ("requirements", "responsibilities", "nice_to_have")]
        extraction_id = previous["id"] if previous else card_id
        created_at = previous["created_at"] if previous else updated_at
        verdict, note = (previous["human_verdict"], previous["human_note"]) if previous and previous["collection_digest"] == digest else (None, None)
        row = [extraction_id, card_id, prompt_id, *fields, canonical(result), created_at, updated_at, digest,
               publication_order, version, verdict, note]
        self.client.insert("hh.vacancy_extractions", [row], column_names=columns)
        return True
