"""Аналитический спрос продолжает читаться из существующего ClickHouse."""

import os
import clickhouse_connect


def clickhouse_client():
    return clickhouse_connect.get_client(host=os.environ.get("FOUNDARY_CH_HOST", "127.0.0.1"), port=int(os.environ.get("FOUNDARY_CH_PORT", os.environ.get("CLICKHOUSE_HTTP_PORT", "11123"))), username=os.environ.get("CLICKHOUSE_USER", "foundary"), password=os.environ.get("CLICKHOUSE_PASSWORD", ""), settings={"readonly": 1}, connect_timeout=5, send_receive_timeout=30)


class ClickHouseVacancyReader:
    def list(self, limit):
        client = clickhouse_client()
        try:
            return list(client.query("SELECT id,vacancy_id,title,url,employer,description,key_skills FROM hh.vacancies FINAL ORDER BY id DESC LIMIT {limit:UInt32}", parameters={"limit": limit}).named_results())
        finally:
            client.close()
