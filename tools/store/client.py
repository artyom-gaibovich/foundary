"""Единая точка подключения к ClickHouse и помощники поверх его особенностей.

Образец — career-system/dags/career_hh/db.py. Отличие: подключение берётся не из Airflow
Connection, а из окружения проекта (.env), потому что команды запускаются на хосте.

Особенности ClickHouse относительно прежнего Postgres:
  * нет SERIAL/RETURNING — суррогатные id генерируются как ``max(id) + 1`` (next_id);
  * нет ON CONFLICT — артефакты analysis append-only (MergeTree), просто дополняются строкой.

Параметры подключения:
  * CLICKHOUSE_USER / CLICKHOUSE_PASSWORD — учётные данные (из .env проекта);
  * FOUNDARY_CH_HOST — хост HTTP-интерфейса (по умолчанию 127.0.0.1);
  * FOUNDARY_CH_PORT — порт HTTP-интерфейса (по умолчанию CLICKHOUSE_HTTP_PORT или 11123).

С хоста ClickHouse виден как 127.0.0.1:${CLICKHOUSE_HTTP_PORT} (проброшенный порт). Внутри
docker-сети — foundary-clickhouse:8123; тогда задать FOUNDARY_CH_HOST/FOUNDARY_CH_PORT явно.
"""

from __future__ import annotations

import os


def get_client():
    """clickhouse_connect-клиент из переменных окружения проекта."""
    import clickhouse_connect

    host = os.environ.get("FOUNDARY_CH_HOST", "127.0.0.1")
    port = int(os.environ.get("FOUNDARY_CH_PORT") or os.environ.get("CLICKHOUSE_HTTP_PORT") or 11123)
    return clickhouse_connect.get_client(
        host=host,
        port=port,
        username=os.environ.get("CLICKHOUSE_USER", "default"),
        password=os.environ.get("CLICKHOUSE_PASSWORD", ""),
    )


def next_id(client, table: str) -> int:
    """Следующий суррогатный id таблицы (в ClickHouse нет автоинкремента).

    ``max(id)`` агрегирует все строки, поэтому новый id гарантированно свободен.
    """
    res = client.query(f"SELECT max(id) FROM {table}")
    cur = res.result_rows[0][0] if res.result_rows else None
    return int(cur) + 1 if cur is not None else 1
